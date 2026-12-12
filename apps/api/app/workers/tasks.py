"""Celery task entrypoints backed by synchronous PostgreSQL JobExecutor."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import sessionmaker

from app.core.celery_app import celery_app, write_worker_heartbeat
from app.core.database import get_sync_engine
from app.workers.executor import JobExecutor

logger = logging.getLogger(__name__)

_sync_engine = None
_session_factory = None


def _get_session_factory():
    global _sync_engine, _session_factory
    if _session_factory is None:
        _sync_engine = get_sync_engine()
        _session_factory = sessionmaker(bind=_sync_engine, expire_on_commit=False)
    return _session_factory


def reset_worker_engine() -> None:
    """Reset worker synchronous engine cleanly (for tests or fork boundaries)."""
    global _sync_engine, _session_factory
    if _sync_engine is not None:
        _sync_engine.dispose()
    _sync_engine = None
    _session_factory = None


@celery_app.task(
    name="app.workers.tasks.process_trace_job",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def process_trace_job(
    self,
    job_id: str,
    trace_id: str | None = None,
    project_id: str | None = None,
    org_id: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Execute a durable trace.process job idempotently."""
    write_worker_heartbeat()
    executor = JobExecutor(_get_session_factory())
    return executor.execute_job(job_id, correlation_id=correlation_id)


@celery_app.task(
    name="app.workers.tasks.aggregate_project_summary_job",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def aggregate_project_summary_job(
    self,
    job_id: str,
    project_id: str | None = None,
    org_id: str | None = None,
    correlation_id: str | None = None,
    **_kwargs,
) -> dict[str, Any]:
    """Recompute authoritative ProjectOperationalSummary."""
    write_worker_heartbeat()
    executor = JobExecutor(_get_session_factory())
    return executor.execute_job(job_id, correlation_id=correlation_id)


@celery_app.task(
    name="app.workers.tasks.eval_run_job",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def eval_run_job(self, job_id: str, correlation_id: str | None = None, **_kwargs) -> dict[str, Any]:
    """Execute a Phase 2 eval.run / eval.* durable job."""
    write_worker_heartbeat()
    executor = JobExecutor(_get_session_factory())
    return executor.execute_job(job_id, correlation_id=correlation_id)


@celery_app.task(
    name="app.workers.tasks.experiment_run_job",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def experiment_run_job(
    self, job_id: str, correlation_id: str | None = None, **_kwargs
) -> dict[str, Any]:
    """Execute a Phase 2 experiment.run durable job."""
    write_worker_heartbeat()
    executor = JobExecutor(_get_session_factory())
    return executor.execute_job(job_id, correlation_id=correlation_id)


@celery_app.task(
    name="app.workers.tasks.security_analysis_job",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def security_analysis_job(
    self, job_id: str, correlation_id: str | None = None, **_kwargs
) -> dict[str, Any]:
    """Execute a Phase 2 security.analysis (guardrail scan) durable job."""
    write_worker_heartbeat()
    executor = JobExecutor(_get_session_factory())
    return executor.execute_job(job_id, correlation_id=correlation_id)


@celery_app.task(
    name="app.workers.tasks.alert_evaluate_job",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def alert_evaluate_job(
    self, job_id: str, correlation_id: str | None = None, **_kwargs
) -> dict[str, Any]:
    """Execute a Phase 2 alert.evaluate durable job."""
    write_worker_heartbeat()
    executor = JobExecutor(_get_session_factory())
    return executor.execute_job(job_id, correlation_id=correlation_id)


@celery_app.task(
    name="app.workers.tasks.regression_compare_job",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def regression_compare_job(
    self, job_id: str, correlation_id: str | None = None, **_kwargs
) -> dict[str, Any]:
    """Execute a Phase 2 regression.compare durable job."""
    write_worker_heartbeat()
    executor = JobExecutor(_get_session_factory())
    return executor.execute_job(job_id, correlation_id=correlation_id)


@celery_app.task(name="app.workers.tasks.evaluate_all_alert_rules")
def evaluate_all_alert_rules() -> dict[str, int]:
    """Periodic: evaluate alert rules for every project that has enabled rules."""
    write_worker_heartbeat()
    from sqlalchemy import select

    from app.models import AlertRule
    from app.workers.phase2_worker import _sync_evaluate_project_alerts

    factory = _get_session_factory()
    projects: set[str] = set()
    with factory() as db:
        rows = (
            db.execute(select(AlertRule.project_id).where(AlertRule.enabled.is_(True)).distinct())
            .scalars()
            .all()
        )
        projects = {str(r) for r in rows}
    fired_total = 0
    for pid in sorted(projects):
        with factory() as db:
            result = _sync_evaluate_project_alerts(db, pid)
            db.commit()
            fired_total += int(result.get("fired_count") or 0)
    return {"projects_evaluated": len(projects), "incidents_fired": fired_total}


@celery_app.task(
    name="app.workers.tasks.future_extension_job",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
)
def future_extension_job(
    self,
    job_id: str,
    correlation_id: str | None = None,
    **_kwargs,
) -> dict[str, Any]:
    """Reserved Phase 2+ extension seam (rejects unimplemented job types to dead-letter)."""
    executor = JobExecutor(_get_session_factory())
    return executor.execute_job(job_id, correlation_id=correlation_id)


@celery_app.task(name="app.workers.tasks.recover_abandoned_jobs")
def recover_abandoned_jobs() -> dict[str, int]:
    """Periodic maintenance task recovering abandoned leases and due retries."""
    write_worker_heartbeat()
    executor = JobExecutor(_get_session_factory())
    return executor.recover_abandoned_leases()


@celery_app.task(name="app.workers.tasks.run_retention_maintenance")
def run_retention_maintenance() -> dict[str, int]:
    """Periodic retention cleanup within bounded batches."""
    write_worker_heartbeat()
    executor = JobExecutor(_get_session_factory())
    return executor.run_retention_cleanup()


@celery_app.task(name="app.workers.tasks.record_worker_heartbeat")
def record_worker_heartbeat() -> dict[str, int]:
    """Record worker liveness heartbeat in Redis & Prometheus gauge."""
    return {"timestamp": write_worker_heartbeat()}
