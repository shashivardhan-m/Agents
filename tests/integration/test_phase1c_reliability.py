"""Phase 1C failure-injection, transactional outbox, worker recovery, rate-limiting, and limits tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.database import to_sync_database_url
from app.core.redis_client import reset_redis_clients
from app.models import (
    AuditLog,
    BackgroundJob,
    JobAttempt,
    JobStatus,
    OutboxEvent,
    OutboxStatus,
    ProjectOperationalSummary,
    TraceProcessingSummary,
)
from app.workers.dispatcher import OutboxDispatcher
from app.workers.executor import JobExecutor


def _sync_session_factory():
    sync_url = to_sync_database_url(settings.DATABASE_URL)
    engine = create_engine(sync_url, poolclass=NullPool)
    return sessionmaker(bind=engine, expire_on_commit=False), engine


def _register_org_project_key(
    client: httpx.Client,
    email: str,
    slug: str,
) -> dict[str, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "name": "Ops Tester"},
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": "StrongPassword123!"},
    )
    assert login.status_code == 200, login.text
    tokens = login.json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    org = client.post(
        "/api/v1/organizations/",
        json={"name": f"Org {slug}", "slug": slug},
        headers=headers,
    )
    assert org.status_code == 201, org.text
    org_id = org.json()["id"]

    proj = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": "Reliability Proj", "environment": "production"},
        headers=headers,
    )
    assert proj.status_code == 201, proj.text
    proj_id = proj.json()["id"]

    key = client.post(
        f"/api/v1/projects/{proj_id}/api-keys",
        json={"name": "ops-sdk-key"},
        headers=headers,
    )
    assert key.status_code == 201, key.text

    return {
        "org_id": org_id,
        "project_id": proj_id,
        "access_token": tokens["access_token"],
        "refresh_token": tokens["refresh_token"],
        "api_key": key.json()["full_key"],
    }


def _trace_payload(trace_id: str | None = None, *, span_count: int = 2) -> dict:
    tid = trace_id or str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    spans = []
    root_id = str(uuid.uuid4())
    for i in range(span_count):
        sid = root_id if i == 0 else str(uuid.uuid4())
        spans.append(
            {
                "span_id": sid,
                "parent_span_id": None if i == 0 else root_id,
                "span_name": f"step-{i}",
                "span_type": "llm" if i > 0 else "agent",
                "status": "ended",
                "start_time": (now + timedelta(milliseconds=i * 10)).isoformat(),
                "end_time": (now + timedelta(milliseconds=i * 10 + 8)).isoformat(),
                "provider": "openai" if i > 0 else None,
                "model": "gpt-4o" if i > 0 else None,
                "input_tokens": 20 if i > 0 else None,
                "output_tokens": 10 if i > 0 else None,
                "total_tokens": 30 if i > 0 else None,
            }
        )
    return {
        "trace_id": tid,
        "name": "phase1c-durable-trace",
        "status": "ended",
        "environment": "production",
        "start_time": now.isoformat(),
        "end_time": (now + timedelta(milliseconds=100)).isoformat(),
        "spans": spans,
    }


def test_atomic_outbox_redis_outage_concurrent_dispatch_and_duplicate_idempotency(
    live_api_url: str,
    monkeypatch: pytest.MonkeyPatch,
):
    """Verify atomic trace+job+outbox persistence during Redis outage, recovery, concurrent dispatch, and idempotent processing."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as client:
        ctx = _register_org_project_key(
            client,
            f"ops-outage-{uuid.uuid4().hex[:8]}@example.com",
            f"ops-outage-{uuid.uuid4().hex[:8]}",
        )

        # Simulate Redis outage by pointing control Redis at an unused port
        try:
            monkeypatch.setattr(settings, "REDIS_PORT", 63999)
            monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:63999/2")
            reset_redis_clients()

            # Security-sensitive login fails closed (503) when Redis is unavailable
            denied_login = client.post(
                "/api/v1/auth/login",
                data={"username": "nobody@example.com", "password": "StrongPassword123!"},
            )
            assert denied_login.status_code == 503
            assert denied_login.headers.get("Retry-After") == "5"

            # Telemetry ingestion stays fail-open with degradation marker & persists outbox durably
            trace_payload = _trace_payload(span_count=2)
            ing = client.post(
                "/api/v1/traces/",
                json=trace_payload,
                headers={"X-API-Key": ctx["api_key"]},
            )
            assert ing.status_code == 201, ing.text
            assert ing.headers.get("X-RateLimit-Degraded") == "true"

            ready_degraded = client.get("/api/v1/system/ready")
            assert ready_degraded.status_code == 200
            assert ready_degraded.json()["status"] == "degraded"
            assert ready_degraded.json()["dependencies"]["redis"] == "degraded"
        finally:
            monkeypatch.undo()
            reset_redis_clients()

    session_factory, engine = _sync_session_factory()
    try:
        # 1. Dispatcher fails transiently without losing OutboxEvent when broker rejects publish
        def failing_publisher(_task_name: str, _payload: dict) -> None:
            raise ConnectionError("Redis broker temporarily unreachable")

        bad_dispatcher = OutboxDispatcher(session_factory, publisher=failing_publisher)
        bad_res = bad_dispatcher.dispatch_once()
        assert bad_res["claimed"] == 1
        assert bad_res["failed"] == 1
        assert bad_res["dispatched"] == 0

        with session_factory() as db:
            ev = db.execute(select(OutboxEvent)).scalar_one()
            assert ev.status == OutboxStatus.PENDING
            assert ev.attempt_count == 1
            # Force next_attempt_at to now so recovery runs immediately in test
            ev.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.commit()

        # 2. Simulate concurrent dispatchers using FOR UPDATE SKIP LOCKED
        published_jobs: list[str] = []

        def recording_publisher(_task_name: str, payload: dict) -> None:
            published_jobs.append(str(payload["job_id"]))

        d1 = OutboxDispatcher(session_factory, publisher=recording_publisher)
        d2 = OutboxDispatcher(session_factory, publisher=recording_publisher)
        r1 = d1.dispatch_once()
        r2 = d2.dispatch_once()
        assert r1["dispatched"] + r2["dispatched"] == 1
        assert len(published_jobs) == 1

        job_id = published_jobs[0]

        # 3. Execute job cleanly AND verify duplicate delivery does NOT inflate summaries
        executor = JobExecutor(session_factory, worker_id="test-worker-1")
        exec_res = executor.execute_job(job_id)
        assert exec_res["status"] == "succeeded"

        dup_res = executor.execute_job(job_id)
        assert dup_res["status"] == "skipped_duplicate"

        with session_factory() as db:
            summary = db.execute(
                select(TraceProcessingSummary).where(
                    TraceProcessingSummary.trace_id == trace_payload["trace_id"]
                )
            ).scalar_one()
            assert summary.span_count == 2
            assert summary.total_tokens == 30
            assert summary.processing_status == "validated_completed"

            proj_sum = db.execute(
                select(ProjectOperationalSummary).where(
                    ProjectOperationalSummary.project_id == ctx["project_id"]
                )
            ).scalar_one()
            assert proj_sum.processed_trace_count == 1
    finally:
        engine.dispose()


def test_worker_crash_lease_recovery_permanent_dlq_and_authorized_replay(
    live_api_url: str,
):
    """Test worker lease expiry recovery, permanent dead-lettering, RBAC replay, and audit logging."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as client:
        ctx = _register_org_project_key(
            client,
            f"ops-dlq-{uuid.uuid4().hex[:8]}@example.com",
            f"ops-dlq-{uuid.uuid4().hex[:8]}",
        )

        # Register a developer member who can read jobs but CANNOT replay
        dev_email = f"ops-dev-{uuid.uuid4().hex[:8]}@example.com"
        assert (
            client.post(
                "/api/v1/auth/register",
                json={"email": dev_email, "password": "StrongPassword123!", "name": "Dev"},
            ).status_code
            == 201
        )
        owner_headers = {"Authorization": f"Bearer {ctx['access_token']}"}
        assert (
            client.post(
                f"/api/v1/organizations/{ctx['org_id']}/members",
                json={"email": dev_email, "role": "developer"},
                headers=owner_headers,
            ).status_code
            == 201
        )
        dev_login = client.post(
            "/api/v1/auth/login",
            data={"username": dev_email, "password": "StrongPassword123!"},
        ).json()
        dev_headers = {"Authorization": f"Bearer {dev_login['access_token']}"}

        trace_payload = _trace_payload()
        assert (
            client.post(
                "/api/v1/traces/",
                json=trace_payload,
                headers={"X-API-Key": ctx["api_key"]},
            ).status_code
            == 201
        )

        session_factory, engine = _sync_session_factory()
        try:
            # 1. Simulate crashed worker holding an expired lease on the trace.process job
            with session_factory() as db:
                job = db.execute(
                    select(BackgroundJob).where(
                        BackgroundJob.trace_id == trace_payload["trace_id"]
                    )
                ).scalar_one()
                job_id = job.id
                job.status = JobStatus.RUNNING
                job.locked_by = "crashed-worker-pid-999"
                job.attempt_count = 1
                job.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=120)
                db.commit()

            executor = JobExecutor(session_factory, worker_id="recovery-worker")
            rec = executor.recover_abandoned_leases()
            assert rec["recovered_leases"] == 1

            with session_factory() as db:
                recovered_job = db.execute(
                    select(BackgroundJob).where(BackgroundJob.id == job_id)
                ).scalar_one()
                assert recovered_job.status == JobStatus.PENDING
                assert recovered_job.last_error_code == "WORKER_LEASE_EXPIRED"

            # 2. Simulate permanent failure -> dead-lettered (no infinite retries)
            with session_factory() as db:
                job = db.execute(
                    select(BackgroundJob).where(BackgroundJob.id == job_id)
                ).scalar_one()
                job.job_metadata = {"simulate_failure": "permanent"}
                db.commit()

            dlq_res = executor.execute_job(job_id)
            assert dlq_res["status"] == "dead_lettered"

            # Developer sees the DLQ job via API, but replay is FORBIDDEN (403)
            jobs_list = client.get(
                f"/api/v1/projects/{ctx['project_id']}/jobs?status=dead_lettered",
                headers=dev_headers,
            )
            assert jobs_list.status_code == 200
            assert jobs_list.json()["meta"]["total"] == 1

            dev_replay = client.post(
                f"/api/v1/projects/{ctx['project_id']}/jobs/{job_id}/replay",
                headers=dev_headers,
            )
            assert dev_replay.status_code == 403

            # Clear simulated fault & authorize OWNER replay
            with session_factory() as db:
                job = db.execute(
                    select(BackgroundJob).where(BackgroundJob.id == job_id)
                ).scalar_one()
                job.job_metadata = {"trace_id": trace_payload["trace_id"]}
                db.commit()

            owner_replay = client.post(
                f"/api/v1/projects/{ctx['project_id']}/jobs/{job_id}/replay",
                headers=owner_headers,
            )
            assert owner_replay.status_code == 200, owner_replay.text
            assert owner_replay.json()["status"] == "pending"

            # Execute replayed job cleanly
            final_res = executor.execute_job(job_id)
            assert final_res["status"] == "succeeded"

            detail = client.get(
                f"/api/v1/projects/{ctx['project_id']}/jobs/{job_id}",
                headers=owner_headers,
            )
            assert detail.status_code == 200
            assert detail.json()["status"] == "succeeded"
            assert len(detail.json()["attempts"]) == 2

            # Verify job.replayed audit event recorded
            audits = client.get(
                f"/api/v1/organizations/{ctx['org_id']}/audit-logs?action=job.replayed",
                headers=owner_headers,
            )
            assert audits.status_code == 200
            assert audits.json()["meta"]["total"] == 1
        finally:
            engine.dispose()


def test_rate_limit_exhaustion_ingestion_limits_and_metrics_endpoint(
    live_api_url: str,
    monkeypatch: pytest.MonkeyPatch,
):
    """Test Redis 429 rate-limit exhaustion per tenant, ingestion limits, and Prometheus metrics."""
    with httpx.Client(base_url=live_api_url, timeout=10.0) as client:
        ctx_a = _register_org_project_key(
            client,
            f"rl-a-{uuid.uuid4().hex[:8]}@example.com",
            f"rl-a-{uuid.uuid4().hex[:8]}",
        )
        ctx_b = _register_org_project_key(
            client,
            f"rl-b-{uuid.uuid4().hex[:8]}@example.com",
            f"rl-b-{uuid.uuid4().hex[:8]}",
        )

        # 1. Enforce resource limits before DB write (nested depth & max spans)
        monkeypatch.setattr(settings, "MAX_SPANS_PER_TRACE", 3)
        too_many_spans = client.post(
            "/api/v1/traces/",
            json=_trace_payload(span_count=4),
            headers={"X-API-Key": ctx_a["api_key"]},
        )
        assert too_many_spans.status_code == 422
        assert "maximum allowed count" in too_many_spans.json()["detail"].lower()

        deep_meta = {"a": {"b": {"c": {"d": {"e": {"f": {"g": {"h": {"i": {"j": 1}}}}}}}}}}
        deep_payload = _trace_payload(span_count=1)
        deep_payload["metadata"] = deep_meta
        too_deep = client.post(
            "/api/v1/traces/",
            json=deep_payload,
            headers={"X-API-Key": ctx_a["api_key"]},
        )
        assert too_deep.status_code == 422

        monkeypatch.setattr(settings, "MAX_INGEST_BODY_BYTES", 512)
        too_large = client.post(
            "/api/v1/traces/",
            json=_trace_payload(span_count=2),
            headers={"X-API-Key": ctx_a["api_key"]},
        )
        assert too_large.status_code == 413

        monkeypatch.undo()

        # Clear prior resource-limit requests before verifying exact 2-per-minute rate threshold
        from app.core.redis_client import get_sync_redis

        r_sync = get_sync_redis()
        for k in r_sync.scan_iter("arp:rl:*"):
            r_sync.delete(k)

        # 2. Enforce Redis sliding-window rate limit per project/API key without blocking Project B
        monkeypatch.setattr(settings, "RATE_LIMIT_INGEST_PER_MIN", 2)
        for _ in range(2):
            ok = client.post(
                "/api/v1/traces/",
                json=_trace_payload(span_count=1),
                headers={"X-API-Key": ctx_a["api_key"]},
            )
            assert ok.status_code == 201

        limited = client.post(
            "/api/v1/traces/",
            json=_trace_payload(span_count=1),
            headers={"X-API-Key": ctx_a["api_key"]},
        )
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) >= 1

        # Project B remains unaffected
        other_ok = client.post(
            "/api/v1/traces/",
            json=_trace_payload(span_count=1),
            headers={"X-API-Key": ctx_b["api_key"]},
        )
        assert other_ok.status_code == 201

        # 3. Verify Prometheus metrics reflect real counters & reject unauthorized when METRICS_TOKEN set
        metrics_resp = client.get("/api/v1/system/metrics")
        assert metrics_resp.status_code == 200
        body = metrics_resp.text
        assert "arp_http_requests_total" in body
        assert "arp_traces_ingested_total" in body
        assert "arp_rate_limit_decisions_total" in body
        assert ctx_a["api_key"] not in body

        monkeypatch.setattr(settings, "METRICS_TOKEN", "internal-scrape-token-123456")
        assert client.get("/api/v1/system/metrics").status_code == 401
        assert (
            client.get(
                "/api/v1/system/metrics",
                headers={"Authorization": "Bearer internal-scrape-token-123456"},
            ).status_code
            == 200
        )


def test_database_outage_readiness_and_retention_cleanup(
    live_api_url: str,
    monkeypatch: pytest.MonkeyPatch,
):
    """Test DB outage rejection on ingestion & readiness, recovery, and bounded retention cleanup."""
    from app.core import database as db_mod
    from app.core.migrate import run_locked_migrations

    # Verify idempotent advisory-locked migration coordinator on live DB
    mig_status = run_locked_migrations()
    assert mig_status["up_to_date"] is True

    with httpx.Client(base_url=live_api_url, timeout=10.0) as client:
        ctx = _register_org_project_key(
            client,
            f"db-outage-{uuid.uuid4().hex[:8]}@example.com",
            f"db-outage-{uuid.uuid4().hex[:8]}",
        )

        # Simulate database outage by temporarily closing/failing AsyncSessionLocal
        orig_session_local = db_mod.AsyncSessionLocal

        class BrokenSession:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return False

            async def execute(self, *_args, **_kwargs):
                from sqlalchemy.exc import OperationalError

                raise OperationalError("SELECT 1", {}, Exception("connection refused"))

            async def rollback(self):
                pass

            async def close(self):
                pass

        try:
            monkeypatch.setattr(db_mod, "AsyncSessionLocal", lambda: BrokenSession())

            ready_down = client.get("/api/v1/system/ready")
            assert ready_down.status_code == 503
            assert ready_down.json()["status"] == "not_ready"
            assert ready_down.json()["dependencies"]["postgres"] == "down"

            # Ingestion MUST NOT falsely return 201 when DB is unavailable
            ing_down = client.post(
                "/api/v1/traces/",
                json=_trace_payload(span_count=1),
                headers={"X-API-Key": ctx["api_key"]},
            )
            assert ing_down.status_code == 503
        finally:
            monkeypatch.setattr(db_mod, "AsyncSessionLocal", orig_session_local)

        # Recovery after database restoration
        ready_up = client.get("/api/v1/system/ready")
        assert ready_up.status_code == 200
        assert ready_up.json()["status"] in ("ready", "degraded")

    # Verify bounded retention cleanup executes cleanly without deleting recent data
    session_factory, engine = _sync_session_factory()
    try:
        executor = JobExecutor(session_factory, worker_id="retention-worker")
        ret = executor.run_retention_cleanup(batch_limit=50)
        assert ret["traces_deleted"] == 0
        assert ret["audits_deleted"] == 0
    finally:
        engine.dispose()
