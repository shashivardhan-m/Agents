"""Transactional outbox dispatcher polling PostgreSQL and publishing reliably to Celery."""

from __future__ import annotations

import logging
import signal
import socket
import sys
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.celery_app import celery_app
from app.core.config import settings
from app.core.database import get_sync_engine
from app.core.metrics import (
    BACKGROUND_JOBS_BACKLOG,
    DISPATCHER_LAST_HEARTBEAT_TIMESTAMP,
    OUTBOX_DISPATCH_LAG_SECONDS,
    OUTBOX_PENDING_EVENTS,
)
from app.core.migrate import wait_for_schema_head
from app.core.redis_client import get_sync_redis
from app.middleware import redact_sensitive_text
from app.models import BackgroundJob, JobStatus, OutboxEvent, OutboxStatus

logger = logging.getLogger(__name__)

DISPATCHER_HEARTBEAT_KEY = "arp:dispatcher:heartbeat"


def default_celery_publisher(task_name: str, payload: dict[str, Any]) -> None:
    """Publish a Celery task by task name and keyword payload."""
    celery_app.send_task(task_name, kwargs=payload)


class OutboxDispatcher:
    """Polls transactional outbox_events using FOR UPDATE SKIP LOCKED and dispatches to Celery."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        publisher: Callable[[str, dict[str, Any]], None] | None = None,
        dispatcher_id: str | None = None,
        lease_seconds: int | None = None,
    ):
        self.session_factory = session_factory
        self.publisher = publisher or default_celery_publisher
        self.dispatcher_id = dispatcher_id or f"disp-{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self.lease_seconds = lease_seconds or settings.OUTBOX_LEASE_SECONDS

    def recover_stale_claims(self, *, batch_size: int = 50) -> int:
        """Reset expired outbox claims and stale DISPATCHED jobs whose broker delivery lapsed."""
        now = datetime.now(UTC)
        stale_cutoff = now - timedelta(seconds=self.lease_seconds)
        recovered = 0

        with self.session_factory() as db:
            outbox_res = db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.status == OutboxStatus.PENDING,
                    OutboxEvent.claimed_at.is_not(None),
                    OutboxEvent.claimed_at < stale_cutoff,
                )
                .values(claimed_at=None, claimed_by=None, next_attempt_at=now)
                .returning(OutboxEvent.id)
            )
            recovered += len(outbox_res.fetchall())

            # Jobs marked DISPATCHED longer than lease without moving to RUNNING are re-armed
            stale_job_ids = [
                row[0]
                for row in db.execute(
                    select(BackgroundJob.id)
                    .where(
                        BackgroundJob.status == JobStatus.DISPATCHED,
                        BackgroundJob.available_at < stale_cutoff,
                    )
                    .limit(batch_size)
                ).fetchall()
            ]
            if stale_job_ids:
                db.execute(
                    update(BackgroundJob)
                    .where(
                        BackgroundJob.id.in_(stale_job_ids),
                        BackgroundJob.status == JobStatus.DISPATCHED,
                    )
                    .values(status=JobStatus.PENDING, available_at=now)
                )
                db.execute(
                    update(OutboxEvent)
                    .where(OutboxEvent.job_id.in_(stale_job_ids))
                    .values(
                        status=OutboxStatus.PENDING,
                        claimed_at=None,
                        claimed_by=None,
                        next_attempt_at=now,
                    )
                )
                recovered += len(stale_job_ids)

            db.commit()
        return recovered

    def dispatch_once(self, *, batch_size: int | None = None) -> dict[str, int]:
        """Claim a bounded batch of pending outbox events and publish each to Celery."""
        limit = batch_size or settings.OUTBOX_BATCH_SIZE
        now = datetime.now(UTC)
        stale_cutoff = now - timedelta(seconds=self.lease_seconds)

        self.recover_stale_claims(batch_size=limit)

        claimed_events: list[dict[str, Any]] = []
        with self.session_factory() as db:
            rows = list(
                db.execute(
                    select(OutboxEvent)
                    .where(
                        OutboxEvent.status == OutboxStatus.PENDING,
                        OutboxEvent.next_attempt_at <= now,
                        or_(
                            OutboxEvent.claimed_at.is_(None),
                            OutboxEvent.claimed_at < stale_cutoff,
                        ),
                    )
                    .order_by(OutboxEvent.created_at)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
            for ev in rows:
                ev.claimed_at = now
                ev.claimed_by = self.dispatcher_id
                claimed_events.append(
                    {
                        "id": ev.id,
                        "job_id": ev.job_id,
                        "task_name": ev.task_name,
                        "payload": ev.payload,
                        "attempt_count": int(ev.attempt_count),
                        "created_at": ev.created_at,
                    }
                )
            db.commit()

        dispatched = 0
        failed = 0

        for ev in claimed_events:
            publish_now = datetime.now(UTC)
            try:
                self.publisher(ev["task_name"], ev["payload"])
                with self.session_factory() as db:
                    db.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.id == ev["id"])
                        .values(
                            status=OutboxStatus.DISPATCHED,
                            dispatched_at=publish_now,
                            claimed_at=None,
                            claimed_by=None,
                            last_error=None,
                        )
                    )
                    # Preserve SUCCEEDED/RUNNING/future-retry if mutated concurrently
                    db.execute(
                        update(BackgroundJob)
                        .where(
                            BackgroundJob.id == ev["job_id"],
                            BackgroundJob.status.in_(
                                [JobStatus.PENDING, JobStatus.RETRY_SCHEDULED]
                            ),
                            BackgroundJob.available_at <= publish_now,
                        )
                        .values(status=JobStatus.DISPATCHED, available_at=publish_now)
                    )
                    db.commit()
                created_at = ev["created_at"]
                if created_at is not None:
                    c_at = created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
                    lag = max(0.0, (publish_now - c_at).total_seconds())
                    OUTBOX_DISPATCH_LAG_SECONDS.observe(lag)
                dispatched += 1
            except Exception as exc:
                failed += 1
                next_attempt = int(ev["attempt_count"]) + 1
                backoff = min(60.0, float(2 ** min(next_attempt, 6)))
                err_msg = redact_sensitive_text(str(exc) or type(exc).__name__)[:500]
                with self.session_factory() as db:
                    db.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.id == ev["id"])
                        .values(
                            status=OutboxStatus.PENDING,
                            attempt_count=next_attempt,
                            next_attempt_at=publish_now + timedelta(seconds=backoff),
                            claimed_at=None,
                            claimed_by=None,
                            last_error=err_msg,
                        )
                    )
                    db.commit()
                logger.warning(
                    "Outbox publish failed job_id=%s attempt=%s backoff=%.1fs err=%s",
                    ev["job_id"],
                    next_attempt,
                    backoff,
                    err_msg,
                )

        self.sync_metrics()
        return {"claimed": len(claimed_events), "dispatched": dispatched, "failed": failed}

    def sync_metrics(self) -> None:
        """Update Prometheus backlog gauges and Redis dispatcher heartbeat."""
        try:
            with self.session_factory() as db:
                counts = dict(
                    db.execute(
                        select(BackgroundJob.status, func.count(BackgroundJob.id)).group_by(
                            BackgroundJob.status
                        )
                    ).fetchall()
                )
                for st in JobStatus:
                    BACKGROUND_JOBS_BACKLOG.labels(status=st.value).set(int(counts.get(st, 0)))

                pending_outbox = int(
                    db.execute(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.status == OutboxStatus.PENDING
                        )
                    ).scalar_one()
                    or 0
                )
                OUTBOX_PENDING_EVENTS.set(pending_outbox)
        except Exception as exc:
            logger.debug("Failed syncing outbox metrics: %s", type(exc).__name__)

        now_ts = time.time()
        DISPATCHER_LAST_HEARTBEAT_TIMESTAMP.set(now_ts)
        try:
            get_sync_redis().set(DISPATCHER_HEARTBEAT_KEY, str(int(now_ts)), ex=60)
        except Exception:
            pass


def run_dispatcher_loop() -> int:
    """Run bounded dispatcher polling loop with graceful shutdown."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings.validate_production_security()
    wait_for_schema_head(max_wait_seconds=90.0)

    engine = get_sync_engine()
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    dispatcher = OutboxDispatcher(session_factory)
    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: Any) -> None:
        logger.info("Dispatcher received signal %s; shutting down cleanly...", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info("Outbox dispatcher started id=%s", dispatcher.dispatcher_id)
    while not stop_event.is_set():
        try:
            res = dispatcher.dispatch_once()
            if res["claimed"] == 0:
                stop_event.wait(settings.OUTBOX_POLL_INTERVAL_SECONDS)
            elif res["failed"] > 0:
                stop_event.wait(min(5.0, settings.OUTBOX_POLL_INTERVAL_SECONDS * 2))
        except Exception as exc:
            logger.error("Dispatcher loop error: %s", redact_sensitive_text(str(exc)))
            stop_event.wait(2.0)

    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(run_dispatcher_loop())
