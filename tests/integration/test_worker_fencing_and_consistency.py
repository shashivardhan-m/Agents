"""PostgreSQL concurrency & fencing tests for ARP-023, ARP-024, ARP-025, and ARP-026."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.database import to_sync_database_url
from app.models import (
    BackgroundJob,
    JobAttempt,
    JobStatus,
    OutboxEvent,
    OutboxStatus,
    ProjectOperationalSummary,
    Trace,
    TraceProcessingSummary,
)
from app.workers.executor import JobExecutor
from app.workers.registry import resolve_task_name


def _sync_session_factory():
    sync_url = to_sync_database_url(settings.DATABASE_URL)
    engine = create_engine(sync_url, poolclass=NullPool)
    return sessionmaker(bind=engine, expire_on_commit=False), engine


def _defer_docker_outbox(session_factory, trace_ids: list[str]) -> None:
    """Prevent the background Docker dispatcher container from racing deterministic worker tests."""
    with session_factory() as db:
        job_ids = [
            row[0]
            for row in db.execute(
                select(BackgroundJob.id).where(BackgroundJob.trace_id.in_(trace_ids))
            ).fetchall()
        ]
        if job_ids:
            for ev in (
                db.execute(select(OutboxEvent).where(OutboxEvent.job_id.in_(job_ids)))
                .scalars()
                .all()
            ):
                ev.next_attempt_at = datetime.now(timezone.utc) + timedelta(minutes=10)
                ev.status = OutboxStatus.DISPATCHED
            for j in (
                db.execute(select(BackgroundJob).where(BackgroundJob.id.in_(job_ids)))
                .scalars()
                .all()
            ):
                if j.status == JobStatus.SUCCEEDED:
                    j.status = JobStatus.PENDING
                    j.completed_at = None
                    j.attempt_count = 0
            db.query(TraceProcessingSummary).filter(
                TraceProcessingSummary.trace_id.in_(trace_ids)
            ).delete(synchronize_session=False)
            db.query(JobAttempt).filter(JobAttempt.job_id.in_(job_ids)).delete(
                synchronize_session=False
            )
            db.commit()


def _register_org_project_key(client: httpx.Client, slug: str) -> dict[str, str]:
    email = f"{slug}@example.com"
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "name": "Fence Tester"},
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
        json={"name": f"Org {slug}", "slug": slug},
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
        json={"name": f"key-{slug}"},
        headers=headers,
    )
    assert key_resp.status_code == 201, key_resp.text
    return {
        "headers": headers,
        "org_id": org_id,
        "project_id": project_id,
        "api_key": key_resp.json()["full_key"],
    }


def _ingest_trace(client: httpx.Client, api_key: str, *, status: str = "ended") -> str:
    now = datetime.now(timezone.utc)
    trace_id = str(uuid.uuid4())
    resp = client.post(
        "/api/v1/traces/",
        headers={"X-API-Key": api_key},
        json={
            "trace_id": trace_id,
            "name": "fencing-test-trace",
            "status": status,
            "start_time": (now - timedelta(milliseconds=150)).isoformat(),
            "end_time": now.isoformat(),
            "duration_ms": 150.0,
            "environment": "development",
            "spans": [
                {
                    "span_id": str(uuid.uuid4()),
                    "span_name": "root-llm",
                    "span_type": "llm",
                    "status": status,
                    "start_time": (now - timedelta(milliseconds=120)).isoformat(),
                    "end_time": now.isoformat(),
                    "duration_ms": 120.0,
                    "provider": "openai",
                    "model": "gpt-4o",
                    "input_tokens": 25,
                    "output_tokens": 10,
                    "total_tokens": 35,
                }
            ],
        },
    )
    assert resp.status_code == 201, resp.text
    return trace_id


def test_worker_ownership_fencing_blocks_stale_worker_after_lease_recovery(
    clean_database,
    live_api_url: str,
):
    with httpx.Client(base_url=live_api_url, timeout=15.0) as app_client:
        ctx = _register_org_project_key(app_client, f"fence-{uuid.uuid4().hex[:6]}")
        trace_id = _ingest_trace(app_client, ctx["api_key"])
    session_factory, engine = _sync_session_factory()
    try:
        _defer_docker_outbox(session_factory, [trace_id])
        with session_factory() as db:
            job = db.execute(
                select(BackgroundJob).where(BackgroundJob.trace_id == trace_id)
            ).scalar_one()
            job_id = job.id

        worker_a = JobExecutor(session_factory, worker_id="worker-a-stale")
        worker_b = JobExecutor(session_factory, worker_id="worker-b-fresh")
        preempt_results: list[dict] = []

        def preempt_with_worker_b(claimed_job_id: str, _ver: int, _token: str) -> None:
            with session_factory() as db:
                j = db.execute(
                    select(BackgroundJob).where(BackgroundJob.id == claimed_job_id)
                ).scalar_one()
                j.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=30)
                db.commit()
            worker_b.recover_abandoned_leases()
            preempt_results.append(worker_b.execute_job(claimed_job_id))

        stale_res = worker_a.execute_job(job_id, on_after_claim=preempt_with_worker_b)
        assert stale_res["status"] == "stale_owner"
        assert len(preempt_results) == 1
        assert preempt_results[0]["status"] == "succeeded"

        with session_factory() as db:
            job = db.execute(select(BackgroundJob).where(BackgroundJob.id == job_id)).scalar_one()
            assert job.status == JobStatus.SUCCEEDED
            assert job.attempt_count == 2
            attempts = list(
                db.execute(
                    select(JobAttempt)
                    .where(JobAttempt.job_id == job_id)
                    .order_by(JobAttempt.attempt_number)
                )
                .scalars()
                .all()
            )
            assert [a.status for a in attempts] == ["stale_aborted", "succeeded"]
            assert attempts[0].error_code == "FENCING_TOKEN_STALE"

            summary = db.execute(
                select(ProjectOperationalSummary).where(
                    ProjectOperationalSummary.project_id == ctx["project_id"]
                )
            ).scalar_one()
            assert summary.processed_trace_count == 1
    finally:
        engine.dispose()


def test_retry_scheduling_premature_duplicate_and_max_attempts_enforcement(
    clean_database,
    live_api_url: str,
):
    with httpx.Client(base_url=live_api_url, timeout=15.0) as app_client:
        ctx = _register_org_project_key(app_client, f"retry-{uuid.uuid4().hex[:6]}")
        trace_id = _ingest_trace(app_client, ctx["api_key"])
    session_factory, engine = _sync_session_factory()
    try:
        with session_factory() as db:
            job_id = str(uuid.uuid4())
            db.add(
                BackgroundJob(
                    id=job_id,
                    org_id=ctx["org_id"],
                    project_id=ctx["project_id"],
                    trace_id=trace_id,
                    job_type="trace.process",
                    status=JobStatus.RETRY_SCHEDULED,
                    attempt_count=1,
                    max_attempts=2,
                    idempotency_key=f"retry-guard:{uuid.uuid4()}",
                    available_at=datetime.now(timezone.utc) + timedelta(seconds=120),
                )
            )
            db.commit()

        executor = JobExecutor(session_factory, worker_id="worker-retry-guard")
        premature = executor.execute_job(job_id)
        assert premature["status"] == "not_ready"

        # Exhausted retry budget on due RETRY_SCHEDULED must move cleanly to DEAD_LETTERED
        with session_factory() as db:
            job = db.execute(select(BackgroundJob).where(BackgroundJob.id == job_id)).scalar_one()
            job.available_at = datetime.now(timezone.utc) - timedelta(seconds=5)
            job.attempt_count = 2
            job.max_attempts = 2
            db.commit()

        rec = executor.recover_abandoned_leases()
        assert rec["dead_lettered"] >= 1
        assert executor.execute_job(job_id)["status"] == "skipped_duplicate"

        with session_factory() as db:
            job = db.execute(select(BackgroundJob).where(BackgroundJob.id == job_id)).scalar_one()
            assert job.status == JobStatus.DEAD_LETTERED
            assert job.attempt_count == 2
    finally:
        engine.dispose()


def test_stale_failure_cannot_overwrite_succeeded_cancelled_replayed_or_reclaimed_job(
    clean_database,
    live_api_url: str,
):
    with httpx.Client(base_url=live_api_url, timeout=15.0) as app_client:
        ctx = _register_org_project_key(app_client, f"stalefail-{uuid.uuid4().hex[:6]}")
        t1 = _ingest_trace(app_client, ctx["api_key"])
        t2 = _ingest_trace(app_client, ctx["api_key"])
        t3 = _ingest_trace(app_client, ctx["api_key"])
    session_factory, engine = _sync_session_factory()
    try:
        executor = JobExecutor(session_factory, worker_id="worker-stale")
        with session_factory() as db:
            j_succ = db.execute(
                select(BackgroundJob).where(BackgroundJob.trace_id == t1)
            ).scalar_one()
            j_canc = db.execute(
                select(BackgroundJob).where(BackgroundJob.trace_id == t2)
            ).scalar_one()
            j_new = db.execute(
                select(BackgroundJob).where(BackgroundJob.trace_id == t3)
            ).scalar_one()

            j_succ.status = JobStatus.SUCCEEDED
            j_succ.version = 5
            j_canc.status = JobStatus.CANCELLED
            j_canc.version = 4
            j_new.status = JobStatus.RUNNING
            j_new.locked_by = "newer-worker:new-attempt"
            j_new.version = 3

            stale_attempts = []
            for j, ver in [(j_succ, 2), (j_canc, 2), (j_new, 2)]:
                aid = str(uuid.uuid4())
                db.add(
                    JobAttempt(
                        id=aid,
                        job_id=j.id,
                        attempt_number=1,
                        status="running",
                        worker_id="worker-stale",
                        started_at=datetime.now(timezone.utc),
                    )
                )
                stale_attempts.append((j.id, aid, ver))
            db.commit()

        for jid, aid, ver in stale_attempts:
            res = executor._record_failure(
                job_id=jid,
                attempt_id=aid,
                expected_version=ver,
                expected_lock_token="worker-stale:old-attempt",
                error_code="TRANSIENT_TIMEOUT",
                error_message="Stale timeout",
                permanent=False,
                started_monotonic=0.0,
            )
            assert res["status"] == "stale_failure_ignored"

        with session_factory() as db:
            assert (
                db.execute(select(BackgroundJob).where(BackgroundJob.trace_id == t1))
                .scalar_one()
                .status
                == JobStatus.SUCCEEDED
            )
            assert (
                db.execute(select(BackgroundJob).where(BackgroundJob.trace_id == t2))
                .scalar_one()
                .status
                == JobStatus.CANCELLED
            )
            j_reclaimed = db.execute(
                select(BackgroundJob).where(BackgroundJob.trace_id == t3)
            ).scalar_one()
            assert j_reclaimed.status == JobStatus.RUNNING
            assert j_reclaimed.locked_by == "newer-worker:new-attempt"
            for _, aid, _ in stale_attempts:
                att = db.execute(select(JobAttempt).where(JobAttempt.id == aid)).scalar_one()
                assert att.status == "stale_failed"
                assert att.error_code == "TRANSIENT_TIMEOUT"
    finally:
        engine.dispose()


def test_concurrent_aggregation_replay_and_retention_summary_consistency(
    clean_database,
    live_api_url: str,
):
    with httpx.Client(base_url=live_api_url, timeout=15.0) as app_client:
        ctx = _register_org_project_key(app_client, f"consist-{uuid.uuid4().hex[:6]}")
        trace_ids = [_ingest_trace(app_client, ctx["api_key"], status="ended") for _ in range(4)]
        err_trace = _ingest_trace(app_client, ctx["api_key"], status="error")
        trace_ids.append(err_trace)

    session_factory, engine = _sync_session_factory()
    try:
        _defer_docker_outbox(session_factory, trace_ids)
        with session_factory() as db:
            job_ids = [
                row[0]
                for row in db.execute(
                    select(BackgroundJob.id).where(BackgroundJob.trace_id.in_(trace_ids))
                ).fetchall()
            ]
            # Add multiple project.aggregate jobs to race with trace.process workers
            agg_ids = []
            for _ in range(3):
                agg_id = str(uuid.uuid4())
                db.add(
                    BackgroundJob(
                        id=agg_id,
                        org_id=ctx["org_id"],
                        project_id=ctx["project_id"],
                        job_type="project.aggregate",
                        status=JobStatus.PENDING,
                        idempotency_key=f"agg:{uuid.uuid4()}",
                        available_at=datetime.now(timezone.utc),
                    )
                )
                agg_ids.append(agg_id)

            # Also create a DLQ job to verify replay reconciles dead_letter_count cleanly
            dlq_job_id = str(uuid.uuid4())
            db.add(
                BackgroundJob(
                    id=dlq_job_id,
                    org_id=ctx["org_id"],
                    project_id=ctx["project_id"],
                    trace_id=trace_ids[0],
                    job_type="trace.process",
                    status=JobStatus.PENDING,
                    job_metadata={"simulate_failure": "permanent"},
                    idempotency_key=f"dlq:{uuid.uuid4()}",
                    available_at=datetime.now(timezone.utc),
                )
            )
            db.commit()

        # Concurrent execution across trace.process and project.aggregate workers
        all_tasks = job_ids + agg_ids
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [
                pool.submit(
                    lambda jid, idx: JobExecutor(
                        session_factory, worker_id=f"w-{idx}"
                    ).execute_job(jid),
                    jid,
                    idx,
                )
                for idx, jid in enumerate(all_tasks)
            ]
            for f in futures:
                assert f.result()["status"] == "succeeded"

        dlq_res = JobExecutor(session_factory, worker_id="w-dlq").execute_job(dlq_job_id)
        assert dlq_res["status"] == "dead_lettered"

        with session_factory() as db:
            summary = db.execute(
                select(ProjectOperationalSummary).where(
                    ProjectOperationalSummary.project_id == ctx["project_id"]
                )
            ).scalar_one()
            assert summary.processed_trace_count == 5
            assert summary.failed_trace_count == 1
            assert summary.dead_letter_count == 1

        # Replay clears DLQ status -> dead_letter_count must reconcile down to 0 immediately
        with httpx.Client(base_url=live_api_url, timeout=15.0) as app_client:
            replay_resp = app_client.post(
                f"/api/v1/projects/{ctx['project_id']}/jobs/{dlq_job_id}/replay",
                headers=ctx["headers"],
            )
            assert replay_resp.status_code == 200, replay_resp.text

        with session_factory() as db:
            summary = db.execute(
                select(ProjectOperationalSummary).where(
                    ProjectOperationalSummary.project_id == ctx["project_id"]
                )
            ).scalar_one()
            assert summary.dead_letter_count == 0

            # Age 1 valid trace past retention window and verify retention reconciles counts
            aged_trace = db.execute(
                select(Trace).where(Trace.trace_id == trace_ids[0])
            ).scalar_one()
            aged_trace.created_at = datetime.now(timezone.utc) - timedelta(days=120)
            db.commit()

        cleanup = JobExecutor(session_factory, worker_id="w-ret").run_retention_cleanup(
            batch_limit=50
        )
        assert cleanup["traces_deleted"] >= 1

        with session_factory() as db:
            summary = db.execute(
                select(ProjectOperationalSummary).where(
                    ProjectOperationalSummary.project_id == ctx["project_id"]
                )
            ).scalar_one()
            remaining = db.execute(
                select(TraceProcessingSummary).where(
                    TraceProcessingSummary.project_id == ctx["project_id"]
                )
            ).scalars().all()
            assert summary.processed_trace_count == len(remaining) == 4
            assert summary.failed_trace_count == 1
            assert resolve_task_name("project.aggregate") == "app.workers.tasks.aggregate_project_summary_job"
    finally:
        engine.dispose()
