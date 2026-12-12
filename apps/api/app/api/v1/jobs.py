"""Project-scoped operational background jobs, dead-letter replay, and status endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import and_, desc, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import (
    ADMIN_ROLES,
    authorize_user_for_project,
    get_current_user,
    require_path_project_admin_access,
    require_path_project_read_access,
)
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.rate_limiter import check_rate_limit
from app.core.redis_client import check_redis_health
from app.middleware import request_id_var
from app.models import (
    BackgroundJob,
    JobStatus,
    OutboxEvent,
    OutboxStatus,
    Project,
    ProjectOperationalSummary,
    User,
)
from app.schemas import (
    BackgroundJobDetailResponse,
    BackgroundJobListResponse,
    BackgroundJobResponse,
    JobAttemptResponse,
    JobReplayResponse,
    JobStatusEnum,
    PaginationMeta,
    ProjectOperationsStatusResponse,
    RetentionConfigRequest,
)
from app.services.audit import AuditService
from app.workers.registry import REPLAYABLE_JOB_STATUSES, resolve_task_name
from app.workers.summary import reconcile_project_operational_summary_async

router = APIRouter()


def _serialize_job(job: BackgroundJob) -> BackgroundJobResponse:
    return BackgroundJobResponse(
        id=uuid.UUID(job.id),
        org_id=uuid.UUID(job.org_id),
        project_id=uuid.UUID(job.project_id),
        trace_id=job.trace_id,
        job_type=job.job_type,
        status=JobStatusEnum(job.status.value),
        attempt_count=job.attempt_count,
        max_attempts=job.max_attempts,
        created_at=job.created_at,
        available_at=job.available_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        lease_expires_at=job.lease_expires_at,
        last_error_code=job.last_error_code,
        sanitized_error=job.sanitized_error,
        correlation_id=job.correlation_id,
        version=job.version,
        result_summary=job.result_summary,
    )


@router.get("/projects/{project_id}/jobs", response_model=BackgroundJobListResponse)
async def list_project_jobs(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    status_filter: str | None = Query(default=None, alias="status"),
    job_type: str | None = Query(default=None),
    error_code: str | None = Query(default=None),
    trace_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """List background jobs scoped strictly to the authorized project."""
    await check_rate_limit(request, response, "management_read")

    filters = [BackgroundJob.project_id == str(project.id)]
    if status_filter:
        try:
            parsed_status = JobStatus(status_filter.lower())
        except ValueError as exc:
            raise ValidationError(f"Invalid job status filter: {status_filter}") from exc
        filters.append(BackgroundJob.status == parsed_status)
    if job_type:
        filters.append(BackgroundJob.job_type == job_type)
    if error_code:
        filters.append(BackgroundJob.last_error_code == error_code)
    if trace_id:
        filters.append(BackgroundJob.trace_id == trace_id)

    where_clause = and_(*filters)
    total = int(
        (await db.execute(select(func.count(BackgroundJob.id)).where(where_clause))).scalar_one()
        or 0
    )
    rows = list(
        (
            await db.execute(
                select(BackgroundJob)
                .where(where_clause)
                .order_by(desc(BackgroundJob.created_at))
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )

    counts_rows = await db.execute(
        select(BackgroundJob.status, func.count(BackgroundJob.id))
        .where(BackgroundJob.project_id == str(project.id))
        .group_by(BackgroundJob.status)
    )
    status_counts = {st.value: 0 for st in JobStatus}
    for st, cnt in counts_rows.fetchall():
        status_counts[st.value] = int(cnt)

    page = (offset // limit) + 1
    return BackgroundJobListResponse(
        data=[_serialize_job(j) for j in rows],
        meta=PaginationMeta(
            total=total,
            page=page,
            page_size=limit,
            has_next=(offset + limit) < total,
            has_prev=offset > 0,
        ),
        status_counts=status_counts,
    )


@router.get("/projects/{project_id}/jobs/{job_id}", response_model=BackgroundJobDetailResponse)
async def get_project_job_detail(
    job_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get job details and execution attempt history within the authorized project."""
    await check_rate_limit(request, response, "management_read")
    res = await db.execute(
        select(BackgroundJob)
        .where(BackgroundJob.id == str(job_id), BackgroundJob.project_id == str(project.id))
        .options(selectinload(BackgroundJob.attempts))
    )
    job = res.scalar_one_or_none()
    if not job:
        raise NotFoundError("Background job not found")

    base = _serialize_job(job)
    attempts = sorted(job.attempts, key=lambda a: a.attempt_number)
    return BackgroundJobDetailResponse(
        **base.model_dump(),
        attempts=[
            JobAttemptResponse(
                id=uuid.UUID(a.id),
                attempt_number=a.attempt_number,
                status=a.status,
                worker_id=a.worker_id,
                started_at=a.started_at,
                finished_at=a.finished_at,
                duration_ms=a.duration_ms,
                error_code=a.error_code,
                sanitized_error=a.sanitized_error,
            )
            for a in attempts
        ],
    )


@router.post("/projects/{project_id}/jobs/{job_id}/replay", response_model=JobReplayResponse)
async def replay_project_job(
    job_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_admin_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Authorize OWNER/ADMIN manual replay of a dead-lettered or failed job."""
    # Re-verify explicit ADMIN role for replay even if token user mutated concurrently
    await authorize_user_for_project(
        uuid.UUID(str(project.id)),
        current_user,
        db,
        required_roles=ADMIN_ROLES,
    )
    await check_rate_limit(request, response, "job_replay")

    res = await db.execute(
        select(BackgroundJob)
        .where(BackgroundJob.id == str(job_id), BackgroundJob.project_id == str(project.id))
        .with_for_update()
    )
    job = res.scalar_one_or_none()
    if not job:
        raise NotFoundError("Background job not found")

    if job.status not in REPLAYABLE_JOB_STATUSES:
        raise ConflictError(
            f"Job in status '{job.status.value}' cannot be replayed; "
            "only dead_lettered or failed jobs are replayable"
        )

    now = datetime.now(UTC)
    previous_status = job.status.value
    job.status = JobStatus.PENDING
    job.available_at = now
    job.completed_at = None
    job.lease_expires_at = None
    job.locked_by = None
    job.max_attempts = max(int(job.max_attempts), int(job.attempt_count) + 3)
    job.version = int(job.version) + 1

    outbox_res = await db.execute(select(OutboxEvent).where(OutboxEvent.job_id == job.id))
    outbox = outbox_res.scalar_one_or_none()
    req_id = request_id_var.get()
    if outbox is not None:
        outbox.status = OutboxStatus.PENDING
        outbox.next_attempt_at = now
        outbox.claimed_at = None
        outbox.claimed_by = None
        outbox.last_error = None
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
                    "correlation_id": req_id,
                },
                status=OutboxStatus.PENDING,
                next_attempt_at=now,
            )
        )

    AuditService(db).add_event(
        action="job.replayed",
        resource_type="background_job",
        resource_id=job.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=req_id,
        sanitized_metadata={
            "previous_status": previous_status,
            "job_type": job.job_type,
            "trace_id": job.trace_id,
            "attempt_count": job.attempt_count,
        },
    )
    await reconcile_project_operational_summary_async(
        db, project_id=str(project.id), org_id=str(project.org_id)
    )
    await db.commit()

    return JobReplayResponse(
        job_id=uuid.UUID(job.id),
        status=JobStatusEnum.PENDING,
        message="Job queued cleanly for replay",
    )


@router.get(
    "/projects/{project_id}/operations/status",
    response_model=ProjectOperationsStatusResponse,
)
async def get_project_operations_status(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get project-scoped ingestion, backlog, failure, and rate-limiter status."""
    await check_rate_limit(request, response, "management_read")
    pid = str(project.id)

    counts_rows = await db.execute(
        select(BackgroundJob.status, func.count(BackgroundJob.id))
        .where(BackgroundJob.project_id == pid)
        .group_by(BackgroundJob.status)
    )
    backlog = {st.value: 0 for st in JobStatus}
    for st, cnt in counts_rows.fetchall():
        backlog[st.value] = int(cnt)

    pending_outbox = int(
        (
            await db.execute(
                select(func.count(OutboxEvent.id))
                .join(BackgroundJob, OutboxEvent.job_id == BackgroundJob.id)
                .where(
                    BackgroundJob.project_id == pid,
                    OutboxEvent.status == OutboxStatus.PENDING,
                )
            )
        ).scalar_one()
        or 0
    )

    summary = (
        await db.execute(
            select(ProjectOperationalSummary).where(ProjectOperationalSummary.project_id == pid)
        )
    ).scalar_one_or_none()

    recent_failures = list(
        (
            await db.execute(
                select(BackgroundJob)
                .where(
                    BackgroundJob.project_id == pid,
                    BackgroundJob.status.in_(
                        [JobStatus.DEAD_LETTERED, JobStatus.FAILED, JobStatus.RETRY_SCHEDULED]
                    ),
                )
                .order_by(desc(BackgroundJob.created_at))
                .limit(10)
            )
        )
        .scalars()
        .all()
    )

    redis_up = await check_redis_health()
    dlq_count = summary.dead_letter_count if summary else backlog.get("dead_lettered", 0)
    ingestion_health = "degraded" if (dlq_count > 0 or not redis_up) else "healthy"

    return ProjectOperationsStatusResponse(
        project_id=uuid.UUID(pid),
        ingestion_health=ingestion_health,
        backlog_counts=backlog,
        pending_outbox_count=pending_outbox,
        processed_trace_count=summary.processed_trace_count if summary else 0,
        failed_trace_count=summary.failed_trace_count if summary else 0,
        dead_letter_count=dlq_count,
        last_processed_at=summary.last_processed_at if summary else None,
        trace_retention_days=(
            summary.trace_retention_days if summary else settings.TRACE_RETENTION_DAYS
        ),
        audit_retention_days=(
            summary.audit_retention_days if summary else settings.AUDIT_LOG_RETENTION_DAYS
        ),
        recent_failures=[_serialize_job(j) for j in recent_failures],
        rate_limit_enabled=settings.RATE_LIMIT_ENABLED,
        rate_limiter_backend="redis" if redis_up else "degraded",
    )


@router.patch(
    "/projects/{project_id}/operations/retention",
    response_model=ProjectOperationsStatusResponse,
)
async def update_project_retention_policy(
    payload: RetentionConfigRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_admin_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update project trace/audit retention configuration with audit logging (OWNER/ADMIN)."""
    await check_rate_limit(request, response, "management_write")
    pid = str(project.id)
    now = datetime.now(UTC)

    stmt = (
        pg_insert(ProjectOperationalSummary)
        .values(
            project_id=pid,
            org_id=str(project.org_id),
            trace_retention_days=payload.trace_retention_days,
            audit_retention_days=payload.audit_retention_days,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[ProjectOperationalSummary.project_id],
            set_={
                "trace_retention_days": payload.trace_retention_days,
                "audit_retention_days": payload.audit_retention_days,
                "updated_at": now,
            },
        )
    )
    await db.execute(stmt)

    AuditService(db).add_event(
        action="retention.config_updated",
        resource_type="project_retention_policy",
        resource_id=project.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "trace_retention_days": payload.trace_retention_days,
            "audit_retention_days": payload.audit_retention_days,
        },
    )
    await reconcile_project_operational_summary_async(
        db, project_id=str(project.id), org_id=str(project.org_id)
    )
    await db.commit()
    return await get_project_operations_status(request, response, project, db)
