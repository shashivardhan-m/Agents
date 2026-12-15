"""Celery application configuration, maintenance Beat schedule, and worker lifecycle hooks."""

from __future__ import annotations

import logging
import time

from celery import Celery
from celery.signals import worker_ready, worker_shutting_down

from app.core.config import settings
from app.core.metrics import WORKER_LAST_HEARTBEAT_TIMESTAMP
from app.core.redis_client import get_sync_redis

logger = logging.getLogger(__name__)

WORKER_HEARTBEAT_KEY = "arp:worker:heartbeat"

celery_app = Celery(
    "agent_reliability",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=300,
    task_soft_time_limit=240,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    broker_connection_retry_on_startup=True,
    worker_max_tasks_per_child=500,
    task_routes=(
        {
            "app.workers.tasks.eval_run_job": {"queue": "neural"},
            "app.workers.tasks.experiment_run_job": {"queue": "neural"},
            "app.workers.tasks.process_trace_job": {"queue": "ops"},
            "app.workers.tasks.aggregate_project_summary_job": {"queue": "ops"},
            "app.workers.tasks.security_analysis_job": {"queue": "ops"},
        }
        if settings.SPLIT_WORKER_QUEUES
        else {}
    ),
    beat_schedule={
        "recover-abandoned-jobs-every-30s": {
            "task": "app.workers.tasks.recover_abandoned_jobs",
            "schedule": 30.0,
        },
        "worker-heartbeat-every-15s": {
            "task": "app.workers.tasks.record_worker_heartbeat",
            "schedule": 15.0,
        },
        "retention-maintenance-hourly": {
            "task": "app.workers.tasks.run_retention_maintenance",
            "schedule": 3600.0,
        },
        "evaluate-alert-rules-every-5m": {
            "task": "app.workers.tasks.evaluate_all_alert_rules",
            "schedule": 300.0,
        },
    },
)


def write_worker_heartbeat() -> int:
    ts = int(time.time())
    WORKER_LAST_HEARTBEAT_TIMESTAMP.set(float(ts))
    try:
        get_sync_redis().set(WORKER_HEARTBEAT_KEY, str(ts), ex=60)
    except Exception:
        pass
    return ts


@worker_ready.connect
def _on_worker_ready(**_kwargs) -> None:
    settings.validate_production_security()
    write_worker_heartbeat()
    logger.info("Celery worker ready and heartbeat recorded")


@worker_shutting_down.connect
def _on_worker_shutdown(**_kwargs) -> None:
    logger.info("Celery worker shutting down gracefully")
