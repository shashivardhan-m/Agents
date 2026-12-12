"""Analysis service for computing metrics and analytics."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Span, SpanType, Trace, TraceStatus
from app.repositories.trace import SpanRepository, TraceRepository


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class AnalysisService:
    """Service for analysis and metrics computation."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.trace_repo = TraceRepository(db)
        self.span_repo = SpanRepository(db)

    async def get_project_metrics(
        self,
        project_id: uuid.UUID,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        provenance: str | None = None,
    ) -> dict:
        """Compute metrics for a project from persisted data."""
        base_project_filters = [Trace.project_id == str(project_id)]
        if start_date:
            base_project_filters.append(Trace.start_time >= _ensure_utc(start_date))
        if end_date:
            base_project_filters.append(Trace.start_time <= _ensure_utc(end_date))

        prov_rows = await self.db.execute(
            select(Trace.provenance, func.count(Trace.trace_id))
            .where(*base_project_filters)
            .group_by(Trace.provenance)
        )
        provenance_breakdown = {row[0]: int(row[1]) for row in prov_rows.fetchall() if row[0]}

        trace_filters = list(base_project_filters)
        if provenance:
            trace_filters.append(Trace.provenance == provenance)

        trace_result = await self.db.execute(
            select(Trace).where(*trace_filters).order_by(desc(Trace.start_time))
        )
        all_traces = list(trace_result.scalars().all())

        total_traces = len(all_traces)
        successful = len([t for t in all_traces if t.status == TraceStatus.ENDED])
        failed = len([t for t in all_traces if t.status == TraceStatus.ERROR])
        in_progress = len(
            [t for t in all_traces if t.status in (TraceStatus.CREATED, TraceStatus.STARTED)]
        )
        success_rate = (successful / total_traces) if total_traces > 0 else 0.0
        failure_rate = (failed / total_traces) if total_traces > 0 else 0.0

        durations = [float(t.duration_ms) for t in all_traces if t.duration_ms is not None]
        sorted_durations = sorted(durations)

        p50 = sorted_durations[len(sorted_durations) // 2] if sorted_durations else 0.0
        p95 = (
            sorted_durations[min(int(len(sorted_durations) * 0.95), len(sorted_durations) - 1)]
            if sorted_durations
            else 0.0
        )

        span_result = await self.db.execute(
            select(
                func.coalesce(func.sum(Span.input_tokens), 0),
                func.coalesce(func.sum(Span.output_tokens), 0),
                func.coalesce(func.sum(Span.total_tokens), 0),
            )
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(*trace_filters)
        )
        row = span_result.first()
        total_input = int(row[0] or 0) if row else 0
        total_output = int(row[1] or 0) if row else 0
        total_tokens = int(row[2] or 0) if row else 0

        cost_rows = await self.db.execute(
            select(
                Span.currency,
                func.sum(Span.estimated_cost),
                func.count(Span.span_id),
            )
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(Span.estimated_cost.is_not(None), *trace_filters)
            .group_by(Span.currency)
        )
        cost_by_currency: dict[str, float] = {}
        known_cost_spans = 0
        for currency, cost_sum, cnt in cost_rows.fetchall():
            cur = currency or "USD"
            cost_by_currency[cur] = float(cost_sum or 0.0)
            known_cost_spans += int(cnt or 0)

        unknown_cost_spans = (
            await self.db.execute(
                select(func.count(Span.span_id))
                .join(Trace, Span.trace_id == Trace.trace_id)
                .where(Span.estimated_cost.is_(None), *trace_filters)
            )
        ).scalar_one()

        model_result = await self.db.execute(
            select(Span.model, func.count(Span.span_id))
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(Span.model.is_not(None), *trace_filters)
            .group_by(Span.model)
            .order_by(desc(func.count(Span.span_id)))
        )
        model_distribution = {row[0]: int(row[1]) for row in model_result.fetchall()}

        provider_dist_result = await self.db.execute(
            select(Span.provider, func.count(Span.span_id))
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(Span.provider.is_not(None), *trace_filters)
            .group_by(Span.provider)
            .order_by(desc(func.count(Span.span_id)))
        )
        provider_distribution = {row[0]: int(row[1]) for row in provider_dist_result.fetchall()}

        ttft_rows = await self.db.execute(
            select(Span.time_to_first_token_ms)
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(Span.time_to_first_token_ms.is_not(None), *trace_filters)
        )
        ttft_vals = sorted(float(r[0]) for r in ttft_rows.fetchall() if r[0] is not None)
        avg_ttft_ms = (sum(ttft_vals) / len(ttft_vals)) if ttft_vals else None
        p95_ttft_ms = (
            ttft_vals[min(int(len(ttft_vals) * 0.95), len(ttft_vals) - 1)] if ttft_vals else None
        )

        streaming_spans = int(
            (
                await self.db.execute(
                    select(func.count(Span.span_id))
                    .join(Trace, Span.trace_id == Trace.trace_id)
                    .where(Span.is_streaming.is_(True), *trace_filters)
                )
            ).scalar_one()
            or 0
        )
        tool_error_spans = int(
            (
                await self.db.execute(
                    select(func.count(Span.span_id))
                    .join(Trace, Span.trace_id == Trace.trace_id)
                    .where(
                        Span.span_type == SpanType.TOOL,
                        Span.status == TraceStatus.ERROR,
                        *trace_filters,
                    )
                )
            ).scalar_one()
            or 0
        )
        provider_error_spans = int(
            (
                await self.db.execute(
                    select(func.count(Span.span_id))
                    .join(Trace, Span.trace_id == Trace.trace_id)
                    .where(
                        Span.span_type == SpanType.LLM,
                        Span.status == TraceStatus.ERROR,
                        *trace_filters,
                    )
                )
            ).scalar_one()
            or 0
        )

        provider_result = await self.db.execute(
            select(Span.provider)
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(Span.provider.is_not(None), Trace.project_id == str(project_id))
            .distinct()
            .order_by(Span.provider)
        )
        available_providers = [r[0] for r in provider_result.fetchall() if r[0]]

        all_models_result = await self.db.execute(
            select(Span.model)
            .join(Trace, Span.trace_id == Trace.trace_id)
            .where(Span.model.is_not(None), Trace.project_id == str(project_id))
            .distinct()
            .order_by(Span.model)
        )
        available_models = [r[0] for r in all_models_result.fetchall() if r[0]]

        failed_traces = [t for t in all_traces if t.status == TraceStatus.ERROR][:5]
        failed_summaries = await self.trace_repo.get_span_summaries(
            [t.trace_id for t in failed_traces]
        )
        recent_failed = [
            {
                "trace_id": t.trace_id,
                "project_id": t.project_id,
                "name": t.name,
                "status": t.status,
                "start_time": t.start_time,
                "end_time": t.end_time,
                "duration_ms": t.duration_ms,
                "environment": t.environment,
                "provenance": t.provenance,
                "metadata": t.trace_metadata,
                "created_at": t.created_at,
                "span_count": failed_summaries.get(t.trace_id, {}).get("span_count", 0),
                "input_tokens": failed_summaries.get(t.trace_id, {}).get("input_tokens"),
                "output_tokens": failed_summaries.get(t.trace_id, {}).get("output_tokens"),
                "total_tokens": failed_summaries.get(t.trace_id, {}).get("total_tokens"),
                "cost_by_currency": failed_summaries.get(t.trace_id, {}).get(
                    "cost_by_currency", {}
                ),
                "models": failed_summaries.get(t.trace_id, {}).get("models", []),
                "providers": failed_summaries.get(t.trace_id, {}).get("providers", []),
            }
            for t in failed_traces
        ]

        return {
            "total_traces": total_traces,
            "successful_executions": successful,
            "failed_executions": failed,
            "in_progress_executions": in_progress,
            "success_rate": success_rate,
            "failure_rate": failure_rate,
            "avg_duration_ms": (sum(durations) / len(durations)) if durations else 0.0,
            "p50_duration_ms": p50,
            "p95_duration_ms": p95,
            "total_input_tokens": total_input,
            "total_output_tokens": total_output,
            "total_tokens": total_tokens,
            "estimated_cost_usd": cost_by_currency.get("USD", 0.0),
            "cost_by_currency": cost_by_currency,
            "known_cost_spans": known_cost_spans,
            "unknown_cost_spans": int(unknown_cost_spans or 0),
            "model_distribution": model_distribution,
            "provider_distribution": provider_distribution,
            "available_models": available_models,
            "available_providers": available_providers,
            "avg_ttft_ms": avg_ttft_ms,
            "p95_ttft_ms": p95_ttft_ms,
            "streaming_spans": streaming_spans,
            "tool_error_spans": tool_error_spans,
            "provider_error_spans": provider_error_spans,
            "provenance_breakdown": provenance_breakdown,
            "recent_failed_executions": recent_failed,
        }

    async def get_trace_volume_over_time(
        self,
        project_id: uuid.UUID,
        days: int = 30,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        bucket: str | None = None,
        provenance: str | None = None,
    ) -> dict:
        """Get trace volume series bucketed by hour or day over the selected date range."""
        now = datetime.now(UTC)
        resolved_end = _ensure_utc(end_date) if end_date is not None else now
        resolved_start = (
            _ensure_utc(start_date)
            if start_date is not None
            else resolved_end - timedelta(days=days)
        )

        span_hours = max(1.0, (resolved_end - resolved_start).total_seconds() / 3600.0)
        resolved_bucket = bucket or ("hour" if span_hours <= 48.0 else "day")
        extra_filters = [Trace.provenance == provenance] if provenance else []

        if resolved_bucket == "hour":
            bucket_expr = func.date_trunc("hour", Trace.start_time)
            result = await self.db.execute(
                select(
                    bucket_expr.label("bucket"),
                    func.count(Trace.trace_id).label("count"),
                    func.count(Trace.trace_id)
                    .filter(Trace.status == TraceStatus.ERROR)
                    .label("errors"),
                )
                .where(
                    Trace.project_id == str(project_id),
                    Trace.start_time >= resolved_start,
                    Trace.start_time <= resolved_end,
                    *extra_filters,
                )
                .group_by(bucket_expr)
                .order_by(bucket_expr)
            )
            counts_by_key = {}
            for row in result.fetchall():
                b = _ensure_utc(row.bucket).replace(minute=0, second=0, microsecond=0)
                counts_by_key[b.isoformat()] = (int(row.count), int(row.errors))

            cursor = resolved_start.replace(minute=0, second=0, microsecond=0)
            end_cursor = resolved_end.replace(minute=0, second=0, microsecond=0)
            data = []
            while cursor <= end_cursor:
                key = cursor.isoformat()
                total_cnt, err_cnt = counts_by_key.get(key, (0, 0))
                data.append({"date": key, "count": total_cnt, "errors": err_cnt})
                cursor += timedelta(hours=1)
            return {"bucket": "hour", "data": data}

        bucket_expr = func.date(Trace.start_time)
        result = await self.db.execute(
            select(
                bucket_expr.label("bucket"),
                func.count(Trace.trace_id).label("count"),
                func.count(Trace.trace_id)
                .filter(Trace.status == TraceStatus.ERROR)
                .label("errors"),
            )
            .where(
                Trace.project_id == str(project_id),
                Trace.start_time >= resolved_start,
                Trace.start_time <= resolved_end,
                *extra_filters,
            )
            .group_by(bucket_expr)
            .order_by(bucket_expr)
        )
        counts_by_day = {
            str(row.bucket): (int(row.count), int(row.errors)) for row in result.fetchall()
        }

        cur_day = resolved_start.date()
        end_day = resolved_end.date()
        data = []
        while cur_day <= end_day:
            key = cur_day.strftime("%Y-%m-%d")
            total_cnt, err_cnt = counts_by_day.get(key, (0, 0))
            data.append({"date": key, "count": total_cnt, "errors": err_cnt})
            cur_day += timedelta(days=1)

        return {"bucket": "day", "data": data}
