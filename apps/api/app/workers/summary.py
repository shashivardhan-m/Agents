"""Authoritative PostgreSQL reconciliation for project operational summaries."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models import (
    BackgroundJob,
    JobStatus,
    ProjectOperationalSummary,
    TraceProcessingSummary,
)


def reconcile_project_operational_summary(
    db: Session,
    *,
    project_id: str,
    org_id: str,
) -> dict[str, Any]:
    """Lock the project operational summary row and reconcile it against authoritative tables."""
    now = datetime.now(UTC)
    db.flush()
    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "unknown"

    if dialect_name == "postgresql":
        db.execute(
            pg_insert(ProjectOperationalSummary)
            .values(
                project_id=project_id,
                org_id=org_id,
                processed_trace_count=0,
                failed_trace_count=0,
                dead_letter_count=0,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=[ProjectOperationalSummary.project_id])
        )
        summary = db.execute(
            select(ProjectOperationalSummary)
            .where(ProjectOperationalSummary.project_id == project_id)
            .with_for_update()
        ).scalar_one()
    else:
        summary = db.execute(
            select(ProjectOperationalSummary).where(
                ProjectOperationalSummary.project_id == project_id
            )
        ).scalar_one_or_none()
        if summary is None:
            summary = ProjectOperationalSummary(
                project_id=project_id,
                org_id=org_id,
                processed_trace_count=0,
                failed_trace_count=0,
                dead_letter_count=0,
                updated_at=now,
            )
            db.add(summary)
            db.flush()

    processed_count = int(
        db.execute(
            select(func.count(TraceProcessingSummary.trace_id)).where(
                TraceProcessingSummary.project_id == project_id
            )
        ).scalar_one()
        or 0
    )
    failed_count = int(
        db.execute(
            select(func.count(TraceProcessingSummary.trace_id)).where(
                TraceProcessingSummary.project_id == project_id,
                TraceProcessingSummary.processing_status == "validated_error",
            )
        ).scalar_one()
        or 0
    )
    dlq_count = int(
        db.execute(
            select(func.count(BackgroundJob.id)).where(
                BackgroundJob.project_id == project_id,
                BackgroundJob.status == JobStatus.DEAD_LETTERED,
            )
        ).scalar_one()
        or 0
    )
    last_processed = db.execute(
        select(func.max(TraceProcessingSummary.processed_at)).where(
            TraceProcessingSummary.project_id == project_id
        )
    ).scalar_one_or_none()

    summary.processed_trace_count = processed_count
    summary.failed_trace_count = failed_count
    summary.dead_letter_count = dlq_count
    summary.last_processed_at = last_processed
    summary.updated_at = now
    db.flush()

    return {
        "project_id": project_id,
        "processed_trace_count": processed_count,
        "failed_trace_count": failed_count,
        "dead_letter_count": dlq_count,
    }


async def reconcile_project_operational_summary_async(
    db: AsyncSession,
    *,
    project_id: str,
    org_id: str,
) -> dict[str, Any]:
    """Async equivalent of project operational summary reconciliation under row lock."""
    now = datetime.now(UTC)
    await db.flush()
    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "unknown"

    if dialect_name == "postgresql":
        await db.execute(
            pg_insert(ProjectOperationalSummary)
            .values(
                project_id=project_id,
                org_id=org_id,
                processed_trace_count=0,
                failed_trace_count=0,
                dead_letter_count=0,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=[ProjectOperationalSummary.project_id])
        )
        summary = (
            await db.execute(
                select(ProjectOperationalSummary)
                .where(ProjectOperationalSummary.project_id == project_id)
                .with_for_update()
            )
        ).scalar_one()
    else:
        summary = (
            await db.execute(
                select(ProjectOperationalSummary).where(
                    ProjectOperationalSummary.project_id == project_id
                )
            )
        ).scalar_one_or_none()
        if summary is None:
            summary = ProjectOperationalSummary(
                project_id=project_id,
                org_id=org_id,
                processed_trace_count=0,
                failed_trace_count=0,
                dead_letter_count=0,
                updated_at=now,
            )
            db.add(summary)
            await db.flush()

    processed_count = int(
        (
            await db.execute(
                select(func.count(TraceProcessingSummary.trace_id)).where(
                    TraceProcessingSummary.project_id == project_id
                )
            )
        ).scalar_one()
        or 0
    )
    failed_count = int(
        (
            await db.execute(
                select(func.count(TraceProcessingSummary.trace_id)).where(
                    TraceProcessingSummary.project_id == project_id,
                    TraceProcessingSummary.processing_status == "validated_error",
                )
            )
        ).scalar_one()
        or 0
    )
    dlq_count = int(
        (
            await db.execute(
                select(func.count(BackgroundJob.id)).where(
                    BackgroundJob.project_id == project_id,
                    BackgroundJob.status == JobStatus.DEAD_LETTERED,
                )
            )
        ).scalar_one()
        or 0
    )
    last_processed = (
        await db.execute(
            select(func.max(TraceProcessingSummary.processed_at)).where(
                TraceProcessingSummary.project_id == project_id
            )
        )
    ).scalar_one_or_none()

    summary.processed_trace_count = processed_count
    summary.failed_trace_count = failed_count
    summary.dead_letter_count = dlq_count
    summary.last_processed_at = last_processed
    summary.updated_at = now
    await db.flush()

    return {
        "project_id": project_id,
        "processed_trace_count": processed_count,
        "failed_trace_count": failed_count,
        "dead_letter_count": dlq_count,
    }
