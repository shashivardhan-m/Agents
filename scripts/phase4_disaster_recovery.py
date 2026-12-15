#!/usr/bin/env python3
"""Phase 4 (Section 4.8) — Backup & Disaster Recovery Validation against arp_p4_postgres."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

PG_USER = os.getenv("PHASE4_PG_USER", "arp_user")
PG_DB = os.getenv("PHASE4_PG_DB", "arp_db_p4")
RESTORE_DB = os.getenv("PHASE4_RESTORE_DB", "arp_db_p4_restored")
API_URL = os.getenv("PHASE4_API_URL", "http://127.0.0.1:28000")
OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "validation" / "phase4"

TABLES = [
    "organizations",
    "projects",
    "users",
    "traces",
    "spans",
    "datasets",
    "dataset_versions",
    "dataset_items",
    "eval_runs",
    "eval_results",
    "experiments",
    "experiment_runs",
    "prompt_templates",
    "prompt_versions",
    "guardrail_decisions",
    "alert_incidents",
    "background_jobs",
]


def _psql(db: str, sql: str) -> str:
    return subprocess.run(
        ["docker", "exec", "arp_p4_postgres", "psql", "-U", PG_USER, "-d", db, "-t", "-A", "-c", sql],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _counts(db: str) -> dict[str, int]:
    parts = [f"'{t}', (SELECT count(*) FROM {t})" for t in TABLES]
    sql = f"SELECT json_build_object({', '.join(parts)});"
    return json.loads(_psql(db, sql))


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {}

    # 1. Record source DB counts and integrity hashes before backup
    source_counts = _counts(PG_DB)
    source_hashes = _psql(PG_DB, "SELECT string_agg(id || ':' || coalesce(content_hash,''), ',' ORDER BY id) FROM dataset_versions;")
    source_orphan_spans = int(_psql(PG_DB, "SELECT count(*) FROM spans s LEFT JOIN traces t ON s.trace_id = t.trace_id WHERE t.trace_id IS NULL;"))

    # 2. Perform compressed custom-format pg_dump inside container /tmp
    dump_path = "/tmp/arp_p4_backup.dump"
    t0 = time.monotonic()
    subprocess.run(
        ["docker", "exec", "arp_p4_postgres", "pg_dump", "-U", PG_USER, "-Fc", "-f", dump_path, PG_DB],
        check=True,
    )
    backup_duration_s = round(time.monotonic() - t0, 3)
    dump_bytes = int(
        subprocess.run(
            ["docker", "exec", "arp_p4_postgres", "stat", "-c", "%s", dump_path],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    )

    # 3. Recreate clean target database and restore via pg_restore
    t1 = time.monotonic()
    subprocess.run(
        ["docker", "exec", "arp_p4_postgres", "psql", "-U", PG_USER, "-d", "postgres", "-c", f"DROP DATABASE IF EXISTS {RESTORE_DB};"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["docker", "exec", "arp_p4_postgres", "psql", "-U", PG_USER, "-d", "postgres", "-c", f"CREATE DATABASE {RESTORE_DB};"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["docker", "exec", "arp_p4_postgres", "pg_restore", "-U", PG_USER, "-d", RESTORE_DB, "--no-owner", "--no-privileges", dump_path],
        check=True,
        capture_output=True,
    )
    restore_duration_s = round(time.monotonic() - t1, 3)

    # 4. Verify record parity, hashes, referential integrity, and tenant isolation on restored DB
    restored_counts = _counts(RESTORE_DB)
    restored_hashes = _psql(RESTORE_DB, "SELECT string_agg(id || ':' || coalesce(content_hash,''), ',' ORDER BY id) FROM dataset_versions;")
    restored_orphan_spans = int(_psql(RESTORE_DB, "SELECT count(*) FROM spans s LEFT JOIN traces t ON s.trace_id = t.trace_id WHERE t.trace_id IS NULL;"))
    restored_eval_fk_orphans = int(_psql(RESTORE_DB, "SELECT count(*) FROM eval_results er LEFT JOIN eval_runs r ON er.eval_run_id = r.id WHERE r.id IS NULL;"))

    # 5. Boot a temporary API container pointing directly at RESTORE_DB to verify app startup + UI API visibility
    t2 = time.monotonic()
    temp_api = "arp_p4_restore_api_check"
    subprocess.run(["docker", "rm", "-f", temp_api], capture_output=True)
    net_name = subprocess.run(
        ["docker", "inspect", "arp_p4_api", "--format", "{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    try:
        temp_secret = os.getenv("PHASE4_DR_SECRET_KEY") or secrets.token_hex(24)
        subprocess.run(
            [
                "docker", "run", "-d", "--name", temp_api,
                "--network", net_name,
                "-p", "127.0.0.1:28009:8000",
                "-e", "APP_ENV=staging",
                "-e", "REQUIRE_SCHEMA_HEAD_ON_STARTUP=true",
                "-e", f"DATABASE_URL=postgresql+asyncpg://{PG_USER}:arp_p4_secret_pass_123@postgres:5432/{RESTORE_DB}",
                "-e", f"POSTGRES_DB={RESTORE_DB}",
                "-e", "POSTGRES_HOST=postgres",
                "-e", f"POSTGRES_USER={PG_USER}",
                "-e", "POSTGRES_PASSWORD=arp_p4_secret_pass_123",
                "-e", "REDIS_HOST=redis",
                "-e", f"SECRET_KEY={temp_secret}",
                "arp_phase4-api:latest",
                "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000",
            ],
            check=True,
            capture_output=True,
        )
        restored_api_ready = False
        for _ in range(25):
            try:
                if httpx.get("http://127.0.0.1:28009/ready", timeout=2.0).status_code == 200:
                    restored_api_ready = True
                    break
            except httpx.HTTPError:
                pass
            time.sleep(1.0)
        assert restored_api_ready, "Restored API container failed readiness check"

        # Verify restored auth + project/trace visibility + cross-tenant isolation on restored DB
        restored_proj_id = _psql(RESTORE_DB, "SELECT id FROM projects ORDER BY created_at LIMIT 1;")
        restored_org_ids = set(
            x.strip()
            for x in _psql(RESTORE_DB, "SELECT id FROM organizations;").splitlines()
            if x.strip()
        )
        reg_tag = uuid.uuid4().hex[:6]
        with httpx.Client(base_url="http://127.0.0.1:28009", timeout=10.0) as rc:
            rc.post("/api/v1/auth/register", json={"email": f"dr-probe-{reg_tag}@example.com", "password": "DrProbePassword!9", "name": "DR Probe"}).raise_for_status()
            ptok = rc.post("/api/v1/auth/login", data={"username": f"dr-probe-{reg_tag}@example.com", "password": "DrProbePassword!9"}).json()["access_token"]
            phdrs = {"Authorization": f"Bearer {ptok}"}
            orgs_seen = rc.get("/api/v1/organizations/", headers=phdrs).json()
            org_items = (
                orgs_seen.get("data") or orgs_seen.get("organizations") or []
                if isinstance(orgs_seen, dict)
                else (orgs_seen if isinstance(orgs_seen, list) else [])
            )
            seen_ids = {o["id"] for o in org_items if isinstance(o, dict) and "id" in o}
            cross_proj = rc.get(f"/api/v1/projects/{restored_proj_id}", headers=phdrs)
            tenant_isolated_on_restored = (len(seen_ids & restored_org_ids) == 0) and (cross_proj.status_code in {403, 404})
    finally:
        subprocess.run(["docker", "rm", "-f", temp_api], capture_output=True)
        subprocess.run(["docker", "exec", "arp_p4_postgres", "rm", "-f", dump_path], capture_output=True)
        subprocess.run(["docker", "exec", "arp_p4_postgres", "psql", "-U", PG_USER, "-d", "postgres", "-c", f"DROP DATABASE IF EXISTS {RESTORE_DB};"], capture_output=True)

    rto_seconds = round(restore_duration_s + (time.monotonic() - t2), 3)
    report = {
        "backup_duration_seconds": backup_duration_s,
        "restore_duration_seconds": restore_duration_s,
        "total_rto_including_app_boot_seconds": rto_seconds,
        "backup_size_bytes": dump_bytes,
        "source_counts": source_counts,
        "restored_counts": restored_counts,
        "exact_row_parity": source_counts == restored_counts,
        "dataset_hashes_match": source_hashes == restored_hashes,
        "referential_integrity": {
            "source_orphan_spans": source_orphan_spans,
            "restored_orphan_spans": restored_orphan_spans,
            "restored_eval_fk_orphans": restored_eval_fk_orphans,
        },
        "restored_api_ready": restored_api_ready,
        "tenant_isolated_on_restored": tenant_isolated_on_restored,
        "observed_data_loss": 0 if source_counts == restored_counts else "MISMATCH",
    }
    (OUT_DIR / "4_8_disaster_recovery.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0 if report["exact_row_parity"] and report["dataset_hashes_match"] and restored_api_ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
