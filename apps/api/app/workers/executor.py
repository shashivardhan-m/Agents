"""Idempotent synchronous SQLAlchemy background job executor for Celery workers."""

from __future__ import annotations

import logging
import socket
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.metrics import (
    JOB_DEAD_LETTERED_TOTAL,
    JOB_EXECUTION_DURATION_SECONDS,
    JOB_EXECUTIONS_TOTAL,
    JOB_RETRIES_TOTAL,
)
from app.middleware import redact_sensitive_text
from app.models import (
    AuditLog,
    BackgroundJob,
    EvalRun,
    ExperimentRun,
    JobAttempt,
    JobStatus,
    OutboxEvent,
    OutboxStatus,
    Project,
    ProjectOperationalSummary,
    Span,
    Trace,
    TraceProcessingSummary,
    TraceStatus,
    UserSession,
)
from app.workers.registry import (
    PermanentJobError,
    TransientJobError,
    assert_valid_transition,
    compute_backoff_seconds,
    resolve_task_name,
)
from app.workers.summary import reconcile_project_operational_summary

logger = logging.getLogger(__name__)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def default_worker_id() -> str:
    return f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"


class JobExecutor:
    """Executes durable PostgreSQL-backed BackgroundJob records idempotently."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        worker_id: str | None = None,
    ):
        self.session_factory = session_factory
        self.worker_id = worker_id or default_worker_id()

    def execute_job(
        self,
        job_id: str,
        *,
        correlation_id: str | None = None,
        on_after_claim: Callable[[str, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Claim a job with row locking & ownership fencing, execute, and record durable outcome."""
        started_monotonic = time.monotonic()
        attempt_id = str(uuid.uuid4())
        attempt_number = 0
        job_type = "unknown"
        lock_token = f"{self.worker_id[:64]}:{attempt_id}"
        claim_version = 0

        # Phase 1: Claim job & create fenced JobAttempt durably
        with self.session_factory() as db:
            job = db.execute(
                select(BackgroundJob).where(BackgroundJob.id == job_id).with_for_update()
            ).scalar_one_or_none()

            if job is None:
                logger.warning("BackgroundJob not found: job_id=%s", job_id)
                return {"status": "not_found", "job_id": job_id}

            job_type = job.job_type
            now = datetime.now(UTC)

            if job.status in (JobStatus.SUCCEEDED, JobStatus.DEAD_LETTERED, JobStatus.CANCELLED):
                JOB_EXECUTIONS_TOTAL.labels(job_type=job_type, outcome="skipped_duplicate").inc()
                return {
                    "status": "skipped_duplicate",
                    "job_id": job_id,
                    "job_status": job.status.value,
                }

            available_at = _as_utc(job.available_at)
            if available_at is not None and available_at > now:
                JOB_EXECUTIONS_TOTAL.labels(job_type=job_type, outcome="not_ready").inc()
                return {
                    "status": "not_ready",
                    "job_id": job_id,
                    "job_status": job.status.value,
                    "available_at": available_at.isoformat(),
                }

            if job.status == JobStatus.RUNNING:
                lease = _as_utc(job.lease_expires_at)
                if lease is not None and lease > now:
                    JOB_EXECUTIONS_TOTAL.labels(job_type=job_type, outcome="already_locked").inc()
                    return {"status": "already_locked", "job_id": job_id}

            if int(job.attempt_count) >= int(job.max_attempts):
                job.status = JobStatus.DEAD_LETTERED
                job.completed_at = now
                job.locked_by = None
                job.lease_expires_at = None
                job.last_error_code = job.last_error_code or "MAX_ATTEMPTS_EXHAUSTED"
                job.sanitized_error = (
                    job.sanitized_error or "Maximum attempts exhausted prior to claim"
                )
                job.version = int(job.version) + 1
                db.execute(
                    update(OutboxEvent)
                    .where(OutboxEvent.job_id == job.id)
                    .values(status=OutboxStatus.FAILED, last_error=job.sanitized_error)
                )
                reconcile_project_operational_summary(
                    db, project_id=job.project_id, org_id=job.org_id
                )
                db.commit()
                JOB_EXECUTIONS_TOTAL.labels(job_type=job_type, outcome="dead_lettered").inc()
                return {
                    "status": "dead_lettered",
                    "job_id": job_id,
                    "reason": "max_attempts_exhausted",
                }

            # Allow expired RUNNING lease recovery, or PENDING/DISPATCHED/RETRY_SCHEDULED claim
            if job.status != JobStatus.RUNNING:
                assert_valid_transition(job.status, JobStatus.RUNNING)

            job.status = JobStatus.RUNNING
            job.attempt_count = int(job.attempt_count) + 1
            attempt_number = job.attempt_count
            job.started_at = job.started_at or now
            job.locked_by = lock_token
            job.lease_expires_at = now + timedelta(seconds=settings.OUTBOX_LEASE_SECONDS)
            job.version = int(job.version) + 1
            claim_version = int(job.version)

            attempt = JobAttempt(
                id=attempt_id,
                job_id=job.id,
                attempt_number=attempt_number,
                status="running",
                worker_id=self.worker_id,
                started_at=now,
            )
            db.add(attempt)
            db.commit()

        if on_after_claim is not None:
            on_after_claim(job_id, claim_version, lock_token)

        # Phase 2: Verify fencing ownership before any durable side effects, then execute
        with self.session_factory() as db:
            job = db.execute(
                select(BackgroundJob).where(BackgroundJob.id == job_id).with_for_update()
            ).scalar_one_or_none()
            attempt = db.execute(
                select(JobAttempt).where(JobAttempt.id == attempt_id)
            ).scalar_one_or_none()

            if job is None:
                return {"status": "not_found", "job_id": job_id}

            now = datetime.now(UTC)
            if (
                job.status != JobStatus.RUNNING
                or int(job.version) != claim_version
                or job.locked_by != lock_token
            ):
                if attempt is not None:
                    attempt.status = "stale_aborted"
                    attempt.finished_at = now
                    attempt.duration_ms = round((time.monotonic() - started_monotonic) * 1000.0, 2)
                    attempt.error_code = "FENCING_TOKEN_STALE"
                    attempt.sanitized_error = "Execution attempt lost ownership prior to processing"
                db.commit()
                JOB_EXECUTIONS_TOTAL.labels(job_type=job.job_type, outcome="stale_owner").inc()
                logger.warning(
                    "Stale worker execution aborted job_id=%s "
                    "expected_version=%s current_version=%s",
                    job.id,
                    claim_version,
                    job.version,
                )
                return {
                    "status": "stale_owner",
                    "job_id": job.id,
                    "attempt_id": attempt_id,
                    "job_status": job.status.value,
                }

            try:
                result_summary = self._dispatch_handler(db, job)
                assert_valid_transition(job.status, JobStatus.SUCCEEDED)
                job.status = JobStatus.SUCCEEDED
                job.completed_at = now
                job.lease_expires_at = None
                job.locked_by = None
                job.last_error_code = None
                job.sanitized_error = None
                job.result_summary = result_summary
                job.version = claim_version + 1

                if attempt is not None:
                    attempt.status = "succeeded"
                    attempt.finished_at = now
                    attempt.duration_ms = round((time.monotonic() - started_monotonic) * 1000.0, 2)

                db.execute(
                    update(OutboxEvent)
                    .where(OutboxEvent.job_id == job.id)
                    .values(status=OutboxStatus.DISPATCHED, dispatched_at=now)
                )
                db.commit()
                elapsed = time.monotonic() - started_monotonic
                JOB_EXECUTION_DURATION_SECONDS.labels(job_type=job.job_type).observe(elapsed)
                JOB_EXECUTIONS_TOTAL.labels(job_type=job.job_type, outcome="succeeded").inc()
                logger.info(
                    "Job succeeded job_id=%s trace_id=%s correlation_id=%s attempt=%s",
                    job.id,
                    job.trace_id,
                    correlation_id or job.correlation_id,
                    attempt_number,
                )
                return {
                    "status": "succeeded",
                    "job_id": job.id,
                    "attempt": attempt_number,
                    "summary": result_summary,
                }

            except PermanentJobError as exc:
                db.rollback()
                return self._record_failure(
                    job_id=job_id,
                    attempt_id=attempt_id,
                    expected_version=claim_version,
                    expected_lock_token=lock_token,
                    error_code=exc.error_code,
                    error_message=exc.message,
                    permanent=True,
                    started_monotonic=started_monotonic,
                )
            except TransientJobError as exc:
                db.rollback()
                return self._record_failure(
                    job_id=job_id,
                    attempt_id=attempt_id,
                    expected_version=claim_version,
                    expected_lock_token=lock_token,
                    error_code=exc.error_code,
                    error_message=exc.message,
                    permanent=False,
                    started_monotonic=started_monotonic,
                )
            except Exception as exc:
                db.rollback()
                return self._record_failure(
                    job_id=job_id,
                    attempt_id=attempt_id,
                    expected_version=claim_version,
                    expected_lock_token=lock_token,
                    error_code=type(exc).__name__[:64],
                    error_message=str(exc) or type(exc).__name__,
                    permanent=False,
                    started_monotonic=started_monotonic,
                )

    def _record_failure(
        self,
        *,
        job_id: str,
        attempt_id: str,
        expected_version: int,
        expected_lock_token: str,
        error_code: str,
        error_message: str,
        permanent: bool,
        started_monotonic: float,
    ) -> dict[str, Any]:
        sanitized_msg = redact_sensitive_text(error_message)[:1000]
        now = datetime.now(UTC)
        elapsed_ms = round((time.monotonic() - started_monotonic) * 1000.0, 2)

        with self.session_factory() as db:
            job = db.execute(
                select(BackgroundJob).where(BackgroundJob.id == job_id).with_for_update()
            ).scalar_one_or_none()
            attempt = db.execute(
                select(JobAttempt).where(JobAttempt.id == attempt_id)
            ).scalar_one_or_none()
            if job is None:
                return {"status": "not_found", "job_id": job_id}

            if (
                job.status != JobStatus.RUNNING
                or int(job.version) != expected_version
                or job.locked_by != expected_lock_token
            ):
                if attempt is not None:
                    attempt.status = "stale_failed"
                    attempt.finished_at = now
                    attempt.duration_ms = elapsed_ms
                    attempt.error_code = error_code[:64]
                    attempt.sanitized_error = sanitized_msg
                db.commit()
                JOB_EXECUTIONS_TOTAL.labels(
                    job_type=job.job_type, outcome="stale_failure_ignored"
                ).inc()
                logger.warning(
                    "Ignored stale failure update job_id=%s status=%s "
                    "expected_version=%s current_version=%s",
                    job.id,
                    job.status.value,
                    expected_version,
                    job.version,
                )
                return {
                    "status": "stale_failure_ignored",
                    "job_id": job.id,
                    "job_status": job.status.value,
                    "attempt_id": attempt_id,
                }

            should_dead_letter = permanent or int(job.attempt_count) >= int(job.max_attempts)
            job.last_error_code = error_code[:64]
            job.sanitized_error = sanitized_msg
            job.locked_by = None
            job.lease_expires_at = None
            job.version = int(job.version) + 1

            if attempt is not None:
                attempt.status = "dead_lettered" if should_dead_letter else "failed"
                attempt.finished_at = now
                attempt.duration_ms = elapsed_ms
                attempt.error_code = error_code[:64]
                attempt.sanitized_error = sanitized_msg

            if should_dead_letter:
                job.status = JobStatus.DEAD_LETTERED
                job.completed_at = now
                meta = job.job_metadata or {}
                if meta.get("eval_run_id"):
                    db.execute(
                        update(EvalRun)
                        .where(EvalRun.id == str(meta["eval_run_id"]))
                        .values(
                            status="failed",
                            error_code=error_code[:64],
                            sanitized_error=sanitized_msg,
                            completed_at=now,
                        )
                    )
                if meta.get("experiment_run_id"):
                    db.execute(
                        update(ExperimentRun)
                        .where(ExperimentRun.id == str(meta["experiment_run_id"]))
                        .values(
                            status="failed",
                            completed_at=now,
                        )
                    )
                reconcile_project_operational_summary(
                    db, project_id=job.project_id, org_id=job.org_id
                )
                db.execute(
                    update(OutboxEvent)
                    .where(OutboxEvent.job_id == job.id)
                    .values(status=OutboxStatus.FAILED, last_error=sanitized_msg)
                )
                db.commit()
                JOB_EXECUTION_DURATION_SECONDS.labels(job_type=job.job_type).observe(
                    time.monotonic() - started_monotonic
                )
                JOB_EXECUTIONS_TOTAL.labels(job_type=job.job_type, outcome="dead_lettered").inc()
                JOB_DEAD_LETTERED_TOTAL.labels(
                    job_type=job.job_type, error_code=error_code[:64]
                ).inc()
                logger.error(
                    "Job dead-lettered job_id=%s type=%s error_code=%s attempts=%s",
                    job.id,
                    job.job_type,
                    error_code,
                    job.attempt_count,
                )
                return {
                    "status": "dead_lettered",
                    "job_id": job.id,
                    "error_code": error_code,
                    "sanitized_error": sanitized_msg,
                }

            backoff_sec = compute_backoff_seconds(int(job.attempt_count))
            next_at = now + timedelta(seconds=backoff_sec)
            job.status = JobStatus.RETRY_SCHEDULED
            job.available_at = next_at
            db.execute(
                update(OutboxEvent)
                .where(OutboxEvent.job_id == job.id)
                .values(
                    status=OutboxStatus.PENDING,
                    next_attempt_at=next_at,
                    claimed_at=None,
                    claimed_by=None,
                    last_error=sanitized_msg,
                )
            )
            db.commit()
            JOB_EXECUTIONS_TOTAL.labels(job_type=job.job_type, outcome="retry_scheduled").inc()
            JOB_RETRIES_TOTAL.labels(job_type=job.job_type).inc()
            return {
                "status": "retry_scheduled",
                "job_id": job.id,
                "retry_in_seconds": round(backoff_sec, 2),
                "error_code": error_code,
            }

    def _increment_dead_letter_summary(self, db: Session, *, project_id: str, org_id: str) -> None:
        reconcile_project_operational_summary(db, project_id=project_id, org_id=org_id)

    def _dispatch_handler(self, db: Session, job: BackgroundJob) -> dict[str, Any]:
        meta = job.job_metadata or {}
        if not settings.is_production and meta.get("simulate_slow_seconds"):
            delay = min(10.0, max(0.0, float(meta["simulate_slow_seconds"])))
            time.sleep(delay)
        if not settings.is_production and meta.get("simulate_failure") == "permanent":
            raise PermanentJobError("SIMULATED_PERMANENT_FAILURE", "Simulated permanent failure")
        if not settings.is_production and meta.get("simulate_failure") == "transient":
            fail_until = int(meta.get("fail_until_attempt", 99))
            if int(job.attempt_count) <= fail_until:
                raise TransientJobError(
                    "SIMULATED_TRANSIENT_FAILURE", "Simulated transient failure"
                )

        if job.job_type == "trace.process":
            return self._handle_process_trace(db, job)
        if job.job_type == "project.aggregate":
            return self._handle_project_aggregate(db, job)
        if job.job_type in {
            "eval.run",
            "eval.hallucination",
            "eval.retrieval",
            "eval.task_completion",
            "security.analysis",
            "experiment.run",
            "alert.evaluate",
            "regression.compare",
        }:
            from app.workers.phase2_worker import (
                execute_alert_evaluation,
                execute_eval_run,
                execute_experiment_run,
                execute_regression_compare,
                execute_security_scan,
            )

            handlers = {
                "security.analysis": execute_security_scan,
                "experiment.run": execute_experiment_run,
                "alert.evaluate": execute_alert_evaluation,
                "regression.compare": execute_regression_compare,
            }
            handler = handlers.get(job.job_type, execute_eval_run)
            return handler(db, job)
        raise PermanentJobError("UNKNOWN_JOB_TYPE", f"Unsupported job type '{job.job_type}'")

    def _handle_process_trace(self, db: Session, job: BackgroundJob) -> dict[str, Any]:
        if not job.trace_id:
            raise PermanentJobError("MISSING_TRACE_ID", "trace.process job requires trace_id")

        trace = db.execute(
            select(Trace).where(Trace.trace_id == job.trace_id, Trace.project_id == job.project_id)
        ).scalar_one_or_none()
        if trace is None:
            raise PermanentJobError("TRACE_NOT_FOUND", "Target trace no longer exists")

        spans = list(
            db.execute(select(Span).where(Span.trace_id == trace.trace_id)).scalars().all()
        )
        span_count = len(spans)
        error_span_count = sum(1 for s in spans if s.status == TraceStatus.ERROR)
        total_input = sum(int(s.input_tokens or 0) for s in spans)
        total_output = sum(int(s.output_tokens or 0) for s in spans)
        total_tokens = sum(
            int(s.total_tokens)
            if s.total_tokens is not None
            else int(s.input_tokens or 0) + int(s.output_tokens or 0)
            for s in spans
        )
        models = sorted({s.model for s in spans if s.model})
        providers = sorted({s.provider for s in spans if s.provider})

        computed_duration = trace.duration_ms
        if computed_duration is None and trace.end_time is not None:
            s_t = (
                trace.start_time
                if trace.start_time.tzinfo
                else trace.start_time.replace(tzinfo=UTC)
            )
            e_t = trace.end_time if trace.end_time.tzinfo else trace.end_time.replace(tzinfo=UTC)
            computed_duration = max(0.0, (e_t - s_t).total_seconds() * 1000.0)

        is_failed = trace.status == TraceStatus.ERROR or error_span_count > 0
        processing_status = (
            "validated_error"
            if is_failed
            else ("validated_completed" if trace.status == TraceStatus.ENDED else "validated_open")
        )

        now = datetime.now(UTC)
        bind = db.get_bind()
        newly_inserted = False
        if bind is not None and bind.dialect.name == "postgresql":
            ins = (
                pg_insert(TraceProcessingSummary)
                .values(
                    trace_id=trace.trace_id,
                    project_id=job.project_id,
                    processing_status=processing_status,
                    span_count=span_count,
                    error_span_count=error_span_count,
                    total_input_tokens=total_input,
                    total_output_tokens=total_output,
                    total_tokens=total_tokens,
                    computed_duration_ms=computed_duration,
                    models=models,
                    providers=providers,
                    source_job_id=job.id,
                    processed_at=now,
                )
                .on_conflict_do_nothing(index_elements=[TraceProcessingSummary.trace_id])
                .returning(TraceProcessingSummary.trace_id)
            )
            inserted_id = db.execute(ins).scalar_one_or_none()
            newly_inserted = inserted_id is not None
            if not newly_inserted:
                db.execute(
                    update(TraceProcessingSummary)
                    .where(TraceProcessingSummary.trace_id == trace.trace_id)
                    .values(
                        processing_status=processing_status,
                        span_count=span_count,
                        error_span_count=error_span_count,
                        total_input_tokens=total_input,
                        total_output_tokens=total_output,
                        total_tokens=total_tokens,
                        computed_duration_ms=computed_duration,
                        models=models,
                        providers=providers,
                        source_job_id=job.id,
                        processed_at=now,
                    )
                )

            reconcile_project_operational_summary(db, project_id=job.project_id, org_id=job.org_id)
        else:
            existing = db.execute(
                select(TraceProcessingSummary).where(
                    TraceProcessingSummary.trace_id == trace.trace_id
                )
            ).scalar_one_or_none()
            if existing is None:
                db.add(
                    TraceProcessingSummary(
                        trace_id=trace.trace_id,
                        project_id=job.project_id,
                        processing_status=processing_status,
                        span_count=span_count,
                        error_span_count=error_span_count,
                        total_input_tokens=total_input,
                        total_output_tokens=total_output,
                        total_tokens=total_tokens,
                        computed_duration_ms=computed_duration,
                        models=models,
                        providers=providers,
                        source_job_id=job.id,
                        processed_at=now,
                    )
                )
            reconcile_project_operational_summary(db, project_id=job.project_id, org_id=job.org_id)

        return {
            "trace_id": trace.trace_id,
            "processing_status": processing_status,
            "span_count": span_count,
            "error_span_count": error_span_count,
            "total_tokens": total_tokens,
            "models": models,
            "providers": providers,
            "computed_duration_ms": computed_duration,
            "newly_recorded": newly_inserted,
        }

    def _handle_project_aggregate(self, db: Session, job: BackgroundJob) -> dict[str, Any]:
        """Recompute authoritative ProjectOperationalSummary from persisted PostgreSQL tables."""
        return reconcile_project_operational_summary(
            db, project_id=job.project_id, org_id=job.org_id
        )

    def recover_abandoned_leases(self, *, batch_size: int = 50) -> dict[str, int]:
        """Recover RUNNING jobs whose worker lease expired and re-arm due RETRY_SCHEDULED jobs."""
        now = datetime.now(UTC)
        recovered_leases = 0
        dead_lettered = 0
        rearmed_retries = 0

        with self.session_factory() as db:
            expired_jobs = list(
                db.execute(
                    select(BackgroundJob)
                    .where(
                        BackgroundJob.status == JobStatus.RUNNING,
                        BackgroundJob.lease_expires_at.is_not(None),
                        BackgroundJob.lease_expires_at < now,
                    )
                    .limit(batch_size)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
            for job in expired_jobs:
                job.locked_by = None
                job.lease_expires_at = None
                job.last_error_code = "WORKER_LEASE_EXPIRED"
                job.sanitized_error = (
                    "Worker lease expired before completion; recovered automatically"
                )
                job.version = int(job.version) + 1

                if int(job.attempt_count) >= int(job.max_attempts):
                    job.status = JobStatus.DEAD_LETTERED
                    job.completed_at = now
                    dead_lettered += 1
                    self._increment_dead_letter_summary(
                        db, project_id=job.project_id, org_id=job.org_id
                    )
                    db.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.job_id == job.id)
                        .values(status=OutboxStatus.FAILED, last_error=job.sanitized_error)
                    )
                else:
                    job.status = JobStatus.PENDING
                    job.available_at = now
                    recovered_leases += 1
                    self._rearm_outbox_event(db, job, now)

            due_retries = list(
                db.execute(
                    select(BackgroundJob)
                    .where(
                        BackgroundJob.status == JobStatus.RETRY_SCHEDULED,
                        BackgroundJob.available_at <= now,
                    )
                    .limit(batch_size)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
            for job in due_retries:
                if int(job.attempt_count) >= int(job.max_attempts):
                    job.status = JobStatus.DEAD_LETTERED
                    job.completed_at = now
                    job.last_error_code = job.last_error_code or "MAX_ATTEMPTS_EXHAUSTED"
                    job.sanitized_error = (
                        job.sanitized_error or "Maximum attempts reached during retry recovery"
                    )
                    job.version = int(job.version) + 1
                    dead_lettered += 1
                    reconcile_project_operational_summary(
                        db, project_id=job.project_id, org_id=job.org_id
                    )
                    db.execute(
                        update(OutboxEvent)
                        .where(OutboxEvent.job_id == job.id)
                        .values(status=OutboxStatus.FAILED, last_error=job.sanitized_error)
                    )
                else:
                    job.status = JobStatus.PENDING
                    job.version = int(job.version) + 1
                    self._rearm_outbox_event(db, job, now)
                    rearmed_retries += 1

            db.commit()

        return {
            "recovered_leases": recovered_leases,
            "dead_lettered": dead_lettered,
            "rearmed_retries": rearmed_retries,
        }

    def _rearm_outbox_event(self, db: Session, job: BackgroundJob, now: datetime) -> None:
        existing = db.execute(
            select(OutboxEvent).where(OutboxEvent.job_id == job.id)
        ).scalar_one_or_none()
        if existing is not None:
            existing.status = OutboxStatus.PENDING
            existing.next_attempt_at = now
            existing.claimed_at = None
            existing.claimed_by = None
        else:
            db.add(
                OutboxEvent(
                    id=str(uuid.uuid4()),
                    job_id=job.id,
                    task_name=resolve_task_name(job.job_type),
                    payload={
                        "job_id": job.id,
                        "trace_id": job.trace_id,
                        "project_id": job.project_id,
                        "org_id": job.org_id,
                        "correlation_id": job.correlation_id,
                    },
                    status=OutboxStatus.PENDING,
                    next_attempt_at=now,
                )
            )

    def run_retention_cleanup(self, *, batch_limit: int = 200) -> dict[str, int]:
        """Enforce documented retention windows cleanly in bounded batches and reconcile counts."""
        now = datetime.now(UTC)
        session_cutoff = now - timedelta(days=30)
        default_trace_cutoff = now - timedelta(days=settings.TRACE_RETENTION_DAYS)
        default_audit_cutoff = now - timedelta(days=settings.AUDIT_LOG_RETENTION_DAYS)

        sessions_deleted = 0
        traces_deleted = 0
        audits_deleted = 0
        affected_projects: dict[str, str] = {}

        with self.session_factory() as db:
            old_sessions = [
                row[0]
                for row in db.execute(
                    select(UserSession.id)
                    .where(UserSession.expires_at < session_cutoff)
                    .limit(batch_limit)
                ).fetchall()
            ]
            if old_sessions:
                db.query(UserSession).filter(UserSession.id.in_(old_sessions)).delete(
                    synchronize_session=False
                )
                sessions_deleted = len(old_sessions)

            project_rows = db.execute(
                select(
                    Project.id,
                    Project.org_id,
                    ProjectOperationalSummary.trace_retention_days,
                    ProjectOperationalSummary.audit_retention_days,
                ).outerjoin(
                    ProjectOperationalSummary, ProjectOperationalSummary.project_id == Project.id
                )
            ).fetchall()

            remaining_trace_budget = batch_limit
            remaining_audit_budget = batch_limit
            for pid, oid, trace_days, audit_days in project_rows:
                p_trace_cutoff = (
                    now - timedelta(days=int(trace_days))
                    if trace_days is not None
                    else default_trace_cutoff
                )
                p_audit_cutoff = (
                    now - timedelta(days=int(audit_days))
                    if audit_days is not None
                    else default_audit_cutoff
                )

                if remaining_trace_budget > 0:
                    old_traces = [
                        row[0]
                        for row in db.execute(
                            select(Trace.trace_id)
                            .where(
                                Trace.project_id == pid,
                                Trace.created_at < p_trace_cutoff,
                            )
                            .limit(remaining_trace_budget)
                        ).fetchall()
                    ]
                    if old_traces:
                        db.query(Trace).filter(Trace.trace_id.in_(old_traces)).delete(
                            synchronize_session=False
                        )
                        traces_deleted += len(old_traces)
                        remaining_trace_budget -= len(old_traces)
                        affected_projects[str(pid)] = str(oid)

                if remaining_audit_budget > 0:
                    old_audits = [
                        row[0]
                        for row in db.execute(
                            select(AuditLog.id)
                            .where(
                                AuditLog.project_id == pid,
                                AuditLog.timestamp < p_audit_cutoff,
                            )
                            .limit(remaining_audit_budget)
                        ).fetchall()
                    ]
                    if old_audits:
                        db.query(AuditLog).filter(AuditLog.id.in_(old_audits)).delete(
                            synchronize_session=False
                        )
                        audits_deleted += len(old_audits)
                        remaining_audit_budget -= len(old_audits)

            if remaining_audit_budget > 0:
                org_audits = [
                    row[0]
                    for row in db.execute(
                        select(AuditLog.id)
                        .where(
                            AuditLog.project_id.is_(None),
                            AuditLog.timestamp < default_audit_cutoff,
                        )
                        .limit(remaining_audit_budget)
                    ).fetchall()
                ]
                if org_audits:
                    db.query(AuditLog).filter(AuditLog.id.in_(org_audits)).delete(
                        synchronize_session=False
                    )
                    audits_deleted += len(org_audits)

            for pid, oid in affected_projects.items():
                reconcile_project_operational_summary(db, project_id=pid, org_id=oid)

            db.commit()

        return {
            "sessions_deleted": sessions_deleted,
            "traces_deleted": traces_deleted,
            "audits_deleted": audits_deleted,
        }
