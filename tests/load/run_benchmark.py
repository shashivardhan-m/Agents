"""Reproducible Locust load benchmark runner measuring API ingestion and worker drain."""

from __future__ import annotations

import csv
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx


def _setup_tenant(api_url: str) -> dict[str, str]:
    email = f"load-{uuid.uuid4().hex[:8]}@example.com"
    pw = "StrongPassword123!"
    with httpx.Client(base_url=api_url, timeout=15.0) as client:
        assert (
            client.post("/api/v1/auth/register", json={"email": email, "password": pw}).status_code
            == 201
        )
        tokens = client.post(
            "/api/v1/auth/login", data={"username": email, "password": pw}
        ).json()
        headers = {"Authorization": f"Bearer {tokens['access_token']}"}
        org = client.post(
            "/api/v1/organizations/",
            json={"name": "Load Bench Org", "slug": f"load-{uuid.uuid4().hex[:8]}"},
            headers=headers,
        ).json()
        proj = client.post(
            f"/api/v1/organizations/{org['id']}/projects",
            json={"name": "Load Bench Proj", "environment": "production"},
            headers=headers,
        ).json()
        key = client.post(
            f"/api/v1/projects/{proj['id']}/api-keys",
            json={"name": "load-key"},
            headers=headers,
        ).json()
        return {
            "org_id": org["id"],
            "project_id": proj["id"],
            "access_token": tokens["access_token"],
            "api_key": key["full_key"],
        }


def _run_locust_stage(
    *,
    api_url: str,
    api_key: str,
    users: int,
    spawn_rate: int,
    run_time: str,
    span_count: int,
) -> dict:
    locustfile = Path(__file__).resolve().parent / "locustfile.py"
    with tempfile.TemporaryDirectory() as tmpdir:
        prefix = Path(tmpdir) / "bench"
        env = os.environ.copy()
        env["ARP_LOAD_API_KEY"] = api_key
        env["ARP_LOAD_SPAN_COUNT"] = str(span_count)

        cmd = [
            sys.executable,
            "-m",
            "locust",
            "-f",
            str(locustfile),
            "--headless",
            "-u",
            str(users),
            "-r",
            str(spawn_rate),
            "-t",
            run_time,
            "--host",
            api_url,
            "--csv",
            str(prefix),
            "--only-summary",
        ]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True)

        stats_csv = Path(f"{prefix}_stats.csv")
        failures_csv = Path(f"{prefix}_failures.csv")

        rows = []
        if stats_csv.exists():
            with open(stats_csv, newline="", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))

        agg = next((r for r in rows if r.get("Name") == "Aggregated"), rows[-1] if rows else {})
        single_row = next((r for r in rows if r.get("Name") == "POST /api/v1/traces/"), {})
        batch_row = next((r for r in rows if r.get("Name") == "POST /api/v1/traces/batch (5)"), {})

        rate_limited = 0
        other_errors = 0
        if failures_csv.exists():
            with open(failures_csv, newline="", encoding="utf-8") as fh:
                for frow in csv.DictReader(fh):
                    occ = int(frow.get("Occurrences", 0) or 0)
                    if "429" in (frow.get("Error") or ""):
                        rate_limited += occ
                    else:
                        other_errors += occ

        single_ok = int(single_row.get("Request Count", 0) or 0) - int(
            single_row.get("Failure Count", 0) or 0
        )
        batch_ok = int(batch_row.get("Request Count", 0) or 0) - int(
            batch_row.get("Failure Count", 0) or 0
        )
        accepted_traces = max(0, single_ok) + max(0, batch_ok) * 5

        return {
            "users": users,
            "spawn_rate": spawn_rate,
            "duration": run_time,
            "exit_code": proc.returncode,
            "total_requests": int(agg.get("Request Count", 0) or 0),
            "failure_count": int(agg.get("Failure Count", 0) or 0),
            "rate_limited_429_count": rate_limited,
            "non_429_error_count": other_errors,
            "rps": float(agg.get("Requests/s", 0.0) or 0.0),
            "p50_ms": float(agg.get("50%", 0.0) or 0.0),
            "p95_ms": float(agg.get("95%", 0.0) or 0.0),
            "p99_ms": float(agg.get("99%", 0.0) or 0.0),
            "accepted_traces": accepted_traces,
            "accepted_spans": accepted_traces * span_count,
        }


def main() -> int:
    api_url = os.environ.get("ARP_LOAD_API_URL", "http://127.0.0.1:18000")
    span_count = int(os.environ.get("ARP_LOAD_SPAN_COUNT", "3"))
    ctx = _setup_tenant(api_url)

    stage_1 = _run_locust_stage(
        api_url=api_url,
        api_key=ctx["api_key"],
        users=5,
        spawn_rate=5,
        run_time="10s",
        span_count=span_count,
    )
    stage_2 = _run_locust_stage(
        api_url=api_url,
        api_key=ctx["api_key"],
        users=20,
        spawn_rate=10,
        run_time="15s",
        span_count=span_count,
    )

    # Measure background worker + outbox queue drain time after load stages
    drain_start = time.monotonic()
    ops_snapshot = {}
    with httpx.Client(
        base_url=api_url,
        headers={"Authorization": f"Bearer {ctx['access_token']}"},
        timeout=10.0,
    ) as client:
        deadline = drain_start + 45.0
        while time.monotonic() < deadline:
            r = client.get(f"/api/v1/projects/{ctx['project_id']}/operations/status")
            if r.status_code == 200:
                ops_snapshot = r.json()
                backlog = ops_snapshot.get("backlog_counts", {})
                pending = (
                    backlog.get("pending", 0)
                    + backlog.get("dispatched", 0)
                    + backlog.get("running", 0)
                )
                if pending == 0 and ops_snapshot.get("pending_outbox_count", 0) == 0:
                    break
            time.sleep(0.5)
    drain_seconds = round(time.monotonic() - drain_start, 2)

    report = {
        "environment": {
            "machine": platform.machine(),
            "system": platform.system(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "spans_per_trace": span_count,
            "api_url": api_url,
        },
        "stages": [stage_1, stage_2],
        "worker_drain_seconds": drain_seconds,
        "final_project_operations_status": ops_snapshot,
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
