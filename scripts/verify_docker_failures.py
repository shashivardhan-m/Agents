#!/usr/bin/env python3
"""Controlled real Docker infrastructure failure & recovery verification (ARP-028)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "apps/api"))

from app.core.config import settings  # noqa: E402
from app.core.database import to_sync_database_url  # noqa: E402
from app.models import (  # noqa: E402
    BackgroundJob,
    JobStatus,
    OutboxEvent,
    OutboxStatus,
    ProjectOperationalSummary,
    Trace,
    TraceStatus,
)
from app.workers.registry import resolve_task_name  # noqa: E402

API_URL = os.environ.get("ARP_TEST_API_URL", "http://127.0.0.1:18000")


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def _wait_until(predicate, *, timeout: float = 45.0, interval: float = 0.25, label: str = "condition"):
    deadline = time.monotonic() + timeout
    last_val = None
    while time.monotonic() < deadline:
        last_val = predicate()
        if last_val:
            return last_val
        time.sleep(interval)
    raise TimeoutError(f"Timed out waiting for {label} (last={last_val!r})")


def main() -> int:
    engine = create_engine(to_sync_database_url(settings.DATABASE_URL), poolclass=NullPool)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    results: dict[str, object] = {"started_at": _ts(), "api_url": API_URL, "scenarios": {}}

    try:
        with httpx.Client(base_url=API_URL, timeout=15.0) as client:
            slug = f"infra-fail-{uuid.uuid4().hex[:8]}"
            email = f"{slug}@example.com"
            reg = client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "StrongPassword123!", "name": "Infra Tester"},
            )
            assert reg.status_code == 201, reg.text
            login = client.post(
                "/api/v1/auth/login",
                data={"username": email, "password": "StrongPassword123!"},
            )
            assert login.status_code == 200, login.text
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            org = client.post(
                "/api/v1/organizations/",
                json={"name": f"Infra {slug}", "slug": slug},
                headers=headers,
            )
            assert org.status_code == 201, org.text
            org_id = org.json()["id"]
            proj = client.post(
                f"/api/v1/organizations/{org_id}/projects",
                json={"name": f"Project {slug}", "environment": "development"},
                headers=headers,
            )
            assert proj.status_code == 201, proj.text
            project_id = proj.json()["id"]
            key_resp = client.post(
                f"/api/v1/projects/{project_id}/api-keys",
                json={"name": "infra-key"},
                headers=headers,
            )
            assert key_resp.status_code == 201, key_resp.text
            api_key = key_resp.json()["full_key"]

            # 1. Stop Redis -> verify readiness down + fail-open trace + durable outbox -> recover
            s1_start = _ts()
            rc, out = _run(["docker", "compose", "stop", "redis"])
            assert rc == 0, out
            ready_down = _wait_until(
                lambda: (r := client.get("/api/v1/system/ready")).status_code in (200, 503)
                and r.json()["dependencies"]["redis"] in ("degraded", "down")
                and r.json(),
                label="redis degraded readiness",
            )
            redis_outage_traces: list[str] = []
            for idx in range(3):
                tid = str(uuid.uuid4())
                now = datetime.now(timezone.utc)
                ing = client.post(
                    "/api/v1/traces/",
                    headers={"X-API-Key": api_key},
                    json={
                        "trace_id": tid,
                        "name": f"redis-outage-{idx}",
                        "status": "ended",
                        "start_time": (now - timedelta(milliseconds=50)).isoformat(),
                        "end_time": now.isoformat(),
                        "duration_ms": 50.0,
                        "spans": [
                            {
                                "span_id": str(uuid.uuid4()),
                                "span_name": "step",
                                "span_type": "llm",
                                "status": "ended",
                                "start_time": (now - timedelta(milliseconds=40)).isoformat(),
                                "end_time": now.isoformat(),
                                "provider": "openai",
                                "model": "gpt-4o",
                                "input_tokens": 10,
                                "output_tokens": 5,
                            }
                        ],
                    },
                )
                assert ing.status_code == 201, ing.text
                assert ing.headers.get("X-RateLimit-Degraded") == "true"
                redis_outage_traces.append(tid)

            with session_factory() as db:
                outbox_cnt = len(
                    db.execute(
                        select(OutboxEvent.id)
                        .join(BackgroundJob, OutboxEvent.job_id == BackgroundJob.id)
                        .where(BackgroundJob.trace_id.in_(redis_outage_traces))
                    ).fetchall()
                )
                assert outbox_cnt == 3

            rc, out = _run(["docker", "compose", "start", "redis"])
            assert rc == 0, out
            _wait_until(
                lambda: client.get("/api/v1/system/ready").status_code == 200,
                label="redis restored readiness",
            )
            _wait_until(
                lambda: (
                    st := client.get(
                        f"/api/v1/projects/{project_id}/operations/status", headers=headers
                    ).json()
                )["processed_trace_count"]
                >= 3
                and st["pending_outbox_count"] == 0,
                label="redis backlog drain",
            )
            results["scenarios"]["redis_outage"] = {
                "status": "PASS",
                "started_at": s1_start,
                "finished_at": _ts(),
                "readiness_during_outage": ready_down["dependencies"],
                "traces_persisted_during_outage": len(redis_outage_traces),
            }

            # 2. Hard SIGKILL worker container mid-job -> restart worker -> lease recovery
            s2_start = _ts()
            slow_trace_id = str(uuid.uuid4())
            slow_job_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc)
            with session_factory() as db:
                db.add(
                    Trace(
                        trace_id=slow_trace_id,
                        project_id=project_id,
                        name="worker-kill-trace",
                        status=TraceStatus.ENDED,
                        start_time=now - timedelta(milliseconds=80),
                        end_time=now,
                        duration_ms=80.0,
                        environment="development",
                    )
                )
                db.flush()
                db.add(
                    BackgroundJob(
                        id=slow_job_id,
                        org_id=org_id,
                        project_id=project_id,
                        trace_id=slow_trace_id,
                        job_type="trace.process",
                        status=JobStatus.PENDING,
                        job_metadata={"simulate_slow_seconds": 6},
                        idempotency_key=f"kill-test:{slow_trace_id}",
                        available_at=now,
                    )
                )
                db.flush()
                db.add(
                    OutboxEvent(
                        id=str(uuid.uuid4()),
                        job_id=slow_job_id,
                        task_name=resolve_task_name("trace.process"),
                        payload={
                            "job_id": slow_job_id,
                            "trace_id": slow_trace_id,
                            "project_id": project_id,
                            "org_id": org_id,
                        },
                        status=OutboxStatus.PENDING,
                        next_attempt_at=now,
                    )
                )
                db.commit()

            def _job_is_running():
                with session_factory() as sdb:
                    row = sdb.execute(
                        select(BackgroundJob).where(BackgroundJob.id == slow_job_id)
                    ).scalar_one()
                    return row.status == JobStatus.RUNNING and row.locked_by is not None

            _wait_until(_job_is_running, timeout=30.0, interval=0.1, label="slow job running in worker")
            rc, kill_out = _run(["docker", "kill", "-s", "SIGKILL", "arp_worker"])
            assert rc == 0, kill_out

            # Clear slow delay metadata so recovered attempt completes promptly, then expire lease
            with session_factory() as db:
                row = db.execute(
                    select(BackgroundJob).where(BackgroundJob.id == slow_job_id)
                ).scalar_one()
                assert row.status == JobStatus.RUNNING
                row.job_metadata = {}
                row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
                db.commit()

            rc, start_out = _run(["docker", "compose", "start", "worker"])
            assert rc == 0, start_out
            _wait_until(
                lambda: _run(
                    [
                        "docker",
                        "compose",
                        "exec",
                        "-T",
                        "worker",
                        "python",
                        "-c",
                        "from app.workers.tasks import recover_abandoned_jobs; print(recover_abandoned_jobs())",
                    ]
                )[0]
                == 0,
                timeout=30.0,
                interval=0.5,
                label="worker ready & recover_abandoned_jobs executed",
            )

            def _slow_job_done():
                with session_factory() as sdb:
                    row = sdb.execute(
                        select(BackgroundJob).where(BackgroundJob.id == slow_job_id)
                    ).scalar_one()
                    return row.status == JobStatus.SUCCEEDED and row.attempt_count == 2

            _wait_until(_slow_job_done, timeout=30.0, label="recovered slow job succeeded")
            results["scenarios"]["worker_sigkill_recovery"] = {
                "status": "PASS",
                "started_at": s2_start,
                "finished_at": _ts(),
                "job_id": slow_job_id,
                "final_attempts": 2,
            }

            # 3. Stop PostgreSQL during ingestion -> verify rejection & readiness -> recover
            s3_start = _ts()
            rc, out = _run(["docker", "compose", "stop", "postgres"])
            assert rc == 0, out
            ready_db_down = _wait_until(
                lambda: (r := client.get("/api/v1/system/ready")).status_code == 503
                and r.json()["dependencies"]["postgres"] == "down"
                and r.json(),
                label="postgres down readiness",
            )
            blocked_trace_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc)
            db_down_payload = {
                "trace_id": blocked_trace_id,
                "name": "pg-outage-trace",
                "status": "ended",
                "start_time": (now - timedelta(milliseconds=30)).isoformat(),
                "end_time": now.isoformat(),
                "spans": [
                    {
                        "span_id": str(uuid.uuid4()),
                        "span_name": "step",
                        "span_type": "llm",
                        "status": "ended",
                        "start_time": (now - timedelta(milliseconds=20)).isoformat(),
                        "end_time": now.isoformat(),
                    }
                ],
            }
            failed_ing = client.post(
                "/api/v1/traces/", headers={"X-API-Key": api_key}, json=db_down_payload
            )
            assert failed_ing.status_code >= 500, f"Expected 5xx when PG down, got {failed_ing.status_code}"

            rc, out = _run(["docker", "compose", "start", "postgres"])
            assert rc == 0, out
            _wait_until(
                lambda: client.get("/api/v1/system/ready").status_code == 200,
                timeout=45.0,
                label="postgres restored readiness",
            )
            recovered_ing = client.post(
                "/api/v1/traces/", headers={"X-API-Key": api_key}, json=db_down_payload
            )
            assert recovered_ing.status_code == 201, recovered_ing.text
            results["scenarios"]["postgres_outage"] = {
                "status": "PASS",
                "started_at": s3_start,
                "finished_at": _ts(),
                "readiness_during_outage": ready_db_down["dependencies"],
                "rejected_status_during_outage": failed_ing.status_code,
                "recovery_ingest_status": recovered_ing.status_code,
            }

            # 4. Dispatcher stop + duplicate Celery delivery -> idempotent single effect
            s4_start = _ts()
            rc, out = _run(["docker", "compose", "stop", "dispatcher"])
            assert rc == 0, out
            dup_trace_id = str(uuid.uuid4())
            dup_resp = client.post(
                "/api/v1/traces/",
                headers={"X-API-Key": api_key},
                json={
                    "trace_id": dup_trace_id,
                    "name": "dup-celery-delivery",
                    "status": "ended",
                    "start_time": (now - timedelta(milliseconds=25)).isoformat(),
                    "end_time": now.isoformat(),
                    "spans": [
                        {
                            "span_id": str(uuid.uuid4()),
                            "span_name": "step",
                            "span_type": "llm",
                            "status": "ended",
                            "start_time": (now - timedelta(milliseconds=20)).isoformat(),
                            "end_time": now.isoformat(),
                        }
                    ],
                },
            )
            assert dup_resp.status_code == 201, dup_resp.text
            with session_factory() as db:
                dup_job = db.execute(
                    select(BackgroundJob).where(BackgroundJob.trace_id == dup_trace_id)
                ).scalar_one()
                dup_job_id = dup_job.id

            # Enqueue same Celery task twice directly while dispatcher is stopped
            rc, out = _run(
                [
                    "docker",
                    "compose",
                    "exec",
                    "-T",
                    "api",
                    "python",
                    "-c",
                    (
                        "from app.core.celery_app import celery_app; "
                        f"celery_app.send_task('app.workers.tasks.process_trace_job', kwargs={{'job_id': '{dup_job_id}'}}); "
                        f"celery_app.send_task('app.workers.tasks.process_trace_job', kwargs={{'job_id': '{dup_job_id}'}})"
                    ),
                ]
            )
            assert rc == 0, out
            rc, out = _run(["docker", "compose", "start", "dispatcher"])
            assert rc == 0, out

            _wait_until(
                lambda: (
                    st := client.get(
                        f"/api/v1/projects/{project_id}/operations/status", headers=headers
                    ).json()
                )["processed_trace_count"]
                == 6
                and st["pending_outbox_count"] == 0,
                label="reconciled count after duplicate delivery == 6",
            )
            with session_factory() as db:
                summary = db.execute(
                    select(ProjectOperationalSummary).where(
                        ProjectOperationalSummary.project_id == project_id
                    )
                ).scalar_one()
                assert summary.processed_trace_count == 6

            results["scenarios"]["dispatcher_interrupt_and_duplicate_delivery"] = {
                "status": "PASS",
                "started_at": s4_start,
                "finished_at": _ts(),
                "expected_processed_traces": 6,
                "observed_processed_traces": 6,
            }

        results["finished_at"] = _ts()
        print(json.dumps(results, indent=2))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
