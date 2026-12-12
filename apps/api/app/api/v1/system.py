"""System endpoints for liveness, readiness, operational degradation, and Prometheus metrics."""

from __future__ import annotations

import secrets
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.celery_app import WORKER_HEARTBEAT_KEY
from app.core.config import settings
from app.core.database import get_db
from app.core.metrics import (
    BACKGROUND_JOBS_BACKLOG,
    DEPENDENCY_UP,
    DISPATCHER_LAST_HEARTBEAT_TIMESTAMP,
    OUTBOX_PENDING_EVENTS,
    WORKER_LAST_HEARTBEAT_TIMESTAMP,
    render_prometheus_metrics,
)
from app.core.migrate import get_schema_status
from app.core.redis_client import get_async_redis
from app.models import BackgroundJob, JobStatus, OutboxEvent, OutboxStatus
from app.workers.dispatcher import DISPATCHER_HEARTBEAT_KEY

router = APIRouter()


@router.get("/version")
async def version():
    """Get application version without leaking secrets or host internals."""
    return {"version": "0.1.0", "environment": settings.APP_ENV}


@router.get("/health")
async def liveness():
    """Process liveness probe (does not fail on temporary downstream hiccups)."""
    return {"status": "healthy"}


async def _collect_dependency_status(db: AsyncSession) -> dict:
    postgres_up = False
    try:
        await db.execute(text("SELECT 1"))
        postgres_up = True
    except Exception:
        postgres_up = False

    DEPENDENCY_UP.labels(dependency="postgres").set(1.0 if postgres_up else 0.0)

    redis_up = False
    worker_hb: int | None = None
    dispatcher_hb: int | None = None
    try:
        redis = get_async_redis()
        redis_up = bool(await redis.ping())
        if redis_up:
            raw_w, raw_d = await redis.mget(WORKER_HEARTBEAT_KEY, DISPATCHER_HEARTBEAT_KEY)
            if raw_w and str(raw_w).isdigit():
                worker_hb = int(raw_w)
                WORKER_LAST_HEARTBEAT_TIMESTAMP.set(float(worker_hb))
            if raw_d and str(raw_d).isdigit():
                dispatcher_hb = int(raw_d)
                DISPATCHER_LAST_HEARTBEAT_TIMESTAMP.set(float(dispatcher_hb))
    except Exception:
        redis_up = False

    DEPENDENCY_UP.labels(dependency="redis").set(1.0 if redis_up else 0.0)

    schema_status = {"up_to_date": False, "current_revision": None, "head_revision": None}
    if postgres_up:
        try:
            schema_status = get_schema_status()
        except Exception:
            pass

    backlog_counts: dict[str, int] = {}
    pending_outbox = 0
    if postgres_up and schema_status.get("up_to_date"):
        try:
            rows = await db.execute(
                select(BackgroundJob.status, func.count(BackgroundJob.id)).group_by(
                    BackgroundJob.status
                )
            )
            backlog_counts = {st.value: 0 for st in JobStatus}
            for st, cnt in rows.fetchall():
                backlog_counts[st.value] = int(cnt)
                BACKGROUND_JOBS_BACKLOG.labels(status=st.value).set(int(cnt))
            pending_outbox = int(
                (
                    await db.execute(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.status == OutboxStatus.PENDING
                        )
                    )
                ).scalar_one()
                or 0
            )
            OUTBOX_PENDING_EVENTS.set(pending_outbox)
        except Exception:
            pass

    now_ts = int(time.time())
    worker_alive = worker_hb is not None and (now_ts - worker_hb) < 120
    dispatcher_alive = dispatcher_hb is not None and (now_ts - dispatcher_hb) < 120

    return {
        "postgres_up": postgres_up,
        "redis_up": redis_up,
        "migrations_up_to_date": bool(schema_status.get("up_to_date")),
        "schema_revision": schema_status.get("current_revision"),
        "worker_available": worker_alive,
        "dispatcher_available": dispatcher_alive,
        "pending_outbox": pending_outbox,
        "job_backlog": backlog_counts,
    }


@router.get("/ready")
async def readiness(response: Response, db: AsyncSession = Depends(get_db)):
    """Readiness check reflecting PostgreSQL, migrations, Redis, worker, and backlog state."""
    info = await _collect_dependency_status(db)

    if not info["postgres_up"] or not info["migrations_up_to_date"]:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "not_ready",
            "dependencies": {
                "postgres": "up" if info["postgres_up"] else "down",
                "redis": "up" if info["redis_up"] else "degraded",
                "migrations": "head" if info["migrations_up_to_date"] else "pending",
                "worker": "up" if info["worker_available"] else "unknown",
                "dispatcher": "up" if info["dispatcher_available"] else "unknown",
            },
            "queue_backlog": {
                "outbox_pending": info["pending_outbox"],
                "jobs": info["job_backlog"],
            },
        }

    degraded = not info["redis_up"]
    return {
        "status": "degraded" if degraded else "ready",
        "dependencies": {
            "postgres": "up",
            "redis": "up" if info["redis_up"] else "degraded",
            "migrations": "head",
            "worker": "up" if info["worker_available"] else "unknown",
            "dispatcher": "up" if info["dispatcher_available"] else "unknown",
        },
        "queue_backlog": {
            "outbox_pending": info["pending_outbox"],
            "jobs": info["job_backlog"],
        },
    }


@router.get("/metrics", include_in_schema=False)
async def prometheus_metrics(
    db: AsyncSession = Depends(get_db),
    authorization: str | None = Header(default=None),
):
    """Expose Prometheus metrics (requires METRICS_TOKEN Bearer when configured)."""
    if settings.METRICS_TOKEN:
        expected = f"Bearer {settings.METRICS_TOKEN}"
        if not authorization or not secrets.compare_digest(authorization, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Metrics authorization required",
            )

    await _collect_dependency_status(db)
    return Response(
        content=render_prometheus_metrics(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
