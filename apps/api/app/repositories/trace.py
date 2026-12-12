"""Trace and span repository for execution data."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import asc, desc, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Environment, Span, Trace, TraceStatus


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class TraceRepository:
    """Repository for Trace entity."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, trace_id: str, project_id: uuid.UUID) -> Trace | None:
        """Get trace by ID within a project."""
        result = await self.db.execute(
            select(Trace).where(Trace.trace_id == trace_id, Trace.project_id == str(project_id))
        )
        return result.scalar_one_or_none()

    async def get_by_id_unscoped(self, trace_id: str) -> Trace | None:
        """Get trace by ID without project filter (internal conflict check only)."""
        result = await self.db.execute(
            select(Trace).where(Trace.trace_id == trace_id).options(selectinload(Trace.spans))
        )
        return result.scalar_one_or_none()

    async def get_by_id_with_spans(self, trace_id: str, project_id: uuid.UUID) -> Trace | None:
        """Get trace with all spans loaded within a project."""
        result = await self.db.execute(
            select(Trace)
            .where(Trace.trace_id == trace_id, Trace.project_id == str(project_id))
            .options(selectinload(Trace.spans))
        )
        return result.scalar_one_or_none()

    async def create(self, trace_id: str, project_id: uuid.UUID, name: str | None = None) -> Trace:
        """Create a new trace."""
        trace = Trace(
            trace_id=trace_id,
            project_id=str(project_id),
            name=name,
            start_time=datetime.now(UTC),
            status=TraceStatus.CREATED,
            environment=Environment.DEVELOPMENT,
        )
        self.db.add(trace)
        await self.db.commit()
        await self.db.refresh(trace)
        return trace

    async def update_status(
        self,
        trace_id: str,
        project_id: uuid.UUID,
        status: TraceStatus,
        end_time: datetime | None = None,
        duration_ms: float | None = None,
    ) -> Trace | None:
        """Update trace status and optionally end time/duration within a project."""
        values: dict = {"status": status}
        if end_time is not None:
            values["end_time"] = _ensure_utc(end_time)
        if duration_ms is not None:
            values["duration_ms"] = duration_ms

        await self.db.execute(
            update(Trace)
            .where(Trace.trace_id == trace_id, Trace.project_id == str(project_id))
            .values(**values)
        )
        await self.db.commit()
        return await self.get_by_id(trace_id, project_id)

    async def finalize(
        self,
        trace_id: str,
        project_id: uuid.UUID,
        end_time: datetime | None = None,
    ) -> Trace | None:
        """Mark trace as ended and calculate duration within a project."""
        trace = await self.get_by_id(trace_id, project_id)
        if not trace:
            return None

        resolved_end = _ensure_utc(end_time) if end_time is not None else datetime.now(UTC)
        resolved_start = _ensure_utc(trace.start_time)
        duration_ms = max(0.0, (resolved_end - resolved_start).total_seconds() * 1000.0)

        await self.db.execute(
            update(Trace)
            .where(Trace.trace_id == trace_id, Trace.project_id == str(project_id))
            .values(
                status=TraceStatus.ENDED,
                end_time=resolved_end,
                duration_ms=duration_ms,
            )
        )
        await self.db.commit()
        return await self.get_by_id(trace_id, project_id)

    async def list(
        self,
        project_id: uuid.UUID,
        limit: int = 100,
        offset: int = 0,
        status: TraceStatus | None = None,
        search: str | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        model: str | None = None,
        provider: str | None = None,
        provenance: str | None = None,
        sort_by: str = "start_time",
        sort_order: str = "desc",
    ) -> tuple[list[Trace], int]:
        """List traces for a project with filtering, sorting, and pagination."""
        base_filter = [Trace.project_id == str(project_id)]
        if status is not None:
            base_filter.append(Trace.status == status)
        if provenance:
            base_filter.append(Trace.provenance == provenance)
        if start_date is not None:
            base_filter.append(Trace.start_time >= _ensure_utc(start_date))
        if end_date is not None:
            base_filter.append(Trace.start_time <= _ensure_utc(end_date))
        if search:
            term = f"%{search.strip()}%"
            base_filter.append(
                or_(
                    Trace.name.ilike(term),
                    Trace.trace_id.ilike(term),
                )
            )
        if model:
            base_filter.append(
                exists().where(
                    Span.trace_id == Trace.trace_id,
                    Span.model == model,
                )
            )
        if provider:
            base_filter.append(
                exists().where(
                    Span.trace_id == Trace.trace_id,
                    Span.provider == provider,
                )
            )

        sort_column = Trace.duration_ms if sort_by == "duration_ms" else Trace.start_time
        order_expr = asc(sort_column) if sort_order == "asc" else desc(sort_column)

        query = (
            select(Trace)
            .where(*base_filter)
            .order_by(order_expr, desc(Trace.start_time))
            .limit(limit)
            .offset(offset)
        )

        result = await self.db.execute(query)
        traces = list(result.scalars().all())

        count_result = await self.db.execute(select(func.count(Trace.trace_id)).where(*base_filter))
        total = count_result.scalar_one()

        return traces, total

    async def get_span_summaries(self, trace_ids: list[str]) -> dict[str, dict]:
        """Aggregate span counts, token sums, cost, models, and providers for trace_ids."""
        if not trace_ids:
            return {}

        agg_result = await self.db.execute(
            select(
                Span.trace_id,
                func.count(Span.span_id),
                func.sum(Span.input_tokens),
                func.sum(Span.output_tokens),
                func.sum(Span.total_tokens),
            )
            .where(Span.trace_id.in_(trace_ids))
            .group_by(Span.trace_id)
        )

        summaries: dict[str, dict] = {
            tid: {
                "span_count": 0,
                "input_tokens": None,
                "output_tokens": None,
                "total_tokens": None,
                "cost_by_currency": {},
                "models": [],
                "providers": [],
            }
            for tid in trace_ids
        }

        for row in agg_result.fetchall():
            tid = row[0]
            summaries[tid]["span_count"] = int(row[1] or 0)
            summaries[tid]["input_tokens"] = int(row[2]) if row[2] is not None else None
            summaries[tid]["output_tokens"] = int(row[3]) if row[3] is not None else None
            summaries[tid]["total_tokens"] = int(row[4]) if row[4] is not None else None

        cost_result = await self.db.execute(
            select(
                Span.trace_id,
                Span.currency,
                func.sum(Span.estimated_cost),
            )
            .where(Span.trace_id.in_(trace_ids), Span.estimated_cost.is_not(None))
            .group_by(Span.trace_id, Span.currency)
        )
        for tid, currency, cost_sum in cost_result.fetchall():
            if cost_sum is not None:
                summaries[tid]["cost_by_currency"][currency or "USD"] = float(cost_sum)

        meta_result = await self.db.execute(
            select(Span.trace_id, Span.model, Span.provider)
            .where(Span.trace_id.in_(trace_ids))
            .distinct()
        )
        for tid, model_name, provider_name in meta_result.fetchall():
            if model_name and model_name not in summaries[tid]["models"]:
                summaries[tid]["models"].append(model_name)
            if provider_name and provider_name not in summaries[tid]["providers"]:
                summaries[tid]["providers"].append(provider_name)

        return summaries


class SpanRepository:
    """Repository for Span entity."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, span_id: str, trace_id: str, project_id: uuid.UUID) -> Span | None:
        """Get span by ID within a trace and project."""
        result = await self.db.execute(
            select(Span)
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(
                Span.span_id == span_id,
                Span.trace_id == trace_id,
                Trace.project_id == str(project_id),
            )
        )
        return result.scalar_one_or_none()

    async def create(self, span_data: dict) -> Span:
        """Create a new span."""
        span = Span(**span_data)
        self.db.add(span)
        await self.db.commit()
        await self.db.refresh(span)
        return span

    async def create_batch(self, spans: list[Span]) -> list[Span]:
        """Create multiple spans in a batch."""
        self.db.add_all(spans)
        await self.db.commit()
        for span in spans:
            await self.db.refresh(span)
        return spans

    async def list_by_trace(self, trace_id: str, project_id: uuid.UUID) -> list[Span]:
        """Get all spans for a trace within a project."""
        result = await self.db.execute(
            select(Span)
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(Span.trace_id == trace_id, Trace.project_id == str(project_id))
            .order_by(Span.start_time)
        )
        return list(result.scalars().all())

    async def count_by_project(
        self,
        project_id: uuid.UUID,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> int:
        """Count spans for a project with optional date filter."""
        query = (
            select(func.count(Span.span_id))
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(Trace.project_id == str(project_id))
        )
        if start_date:
            query = query.where(Span.start_time >= _ensure_utc(start_date))
        if end_date:
            query = query.where(Span.start_time <= _ensure_utc(end_date))
        result = await self.db.execute(query)
        return result.scalar_one()
