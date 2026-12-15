"""Trace service for trace ingestion, graph validation, idempotency, and management."""

import hashlib
import json
import logging
import secrets
import uuid
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ConflictError, ValidationError
from app.core.limits import (
    validate_span_attributes,
    validate_trace_resource_limits,
)
from app.core.metrics import SPANS_INGESTED_TOTAL, TRACES_INGESTED_TOTAL
from app.middleware import redact_sensitive_text, request_id_var
from app.models import (
    BackgroundJob,
    Environment,
    JobStatus,
    OutboxEvent,
    OutboxStatus,
    Span,
    SpanType,
    Trace,
    TraceStatus,
)
from app.repositories.audit import AuditRepository
from app.repositories.project import ProjectRepository
from app.repositories.trace import SpanRepository, TraceRepository

VALID_PROVENANCES = frozenset(
    {"live_provider", "deterministic_fixture", "failure_demo", "user_submitted"}
)


def _parse_provenance(value: Any) -> str:
    if value is None:
        return "user_submitted"
    raw = value.value if isinstance(value, Enum) else str(value).strip().lower()
    if raw not in VALID_PROVENANCES:
        raise ValidationError(f"Invalid trace provenance '{value}'")
    return raw


logger = logging.getLogger(__name__)

MAX_SPAN_DEPTH = 256


def _parse_uuid(value: Any, field_name: str) -> str:
    """Validate and normalize a UUID value to its canonical string form."""
    if value is None:
        raise ValidationError(f"{field_name} is required")
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValidationError(f"Invalid UUID for {field_name}") from exc


def _parse_datetime(value: Any, field_name: str, *, required: bool = False) -> datetime | None:
    """Validate and normalize a datetime/ISO-8601 string to timezone-aware UTC."""
    if value is None:
        if required:
            raise ValidationError(f"{field_name} is required")
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        normalized = value.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(normalized)
        except ValueError as exc:
            raise ValidationError(f"Invalid timestamp for {field_name}") from exc
    else:
        raise ValidationError(f"Invalid timestamp type for {field_name}")

    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_enum(enum_cls, value: Any, field_name: str, default=None):
    """Validate and convert an enum or string value."""
    if value is None:
        if default is not None:
            return default
        raise ValidationError(f"{field_name} is required")
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, Enum):
        value = value.value
    try:
        return enum_cls(str(value).lower() if isinstance(value, str) else value)
    except ValueError as exc:
        raise ValidationError(f"Invalid {field_name}") from exc


def _normalize_float(val: float | None, digits: int = 6) -> float | None:
    if val is None:
        return None
    return round(float(val), digits)


def _canonical_span_dict(
    *,
    span_id: str,
    parent_span_id: str | None,
    span_name: str,
    span_type: SpanType,
    status: TraceStatus,
    start_time: datetime,
    end_time: datetime | None,
    duration_ms: float | None,
    provider: str | None,
    model: str | None,
    input_tokens: int | None,
    output_tokens: int | None,
    total_tokens: int | None,
    estimated_cost: float | None,
    currency: str,
    time_to_first_token_ms: float | None,
    is_streaming: bool | None,
    finish_reason: str | None,
    provider_request_id: str | None,
    usage_source: str | None,
    pricing_version: str | None,
    error_type: str | None,
    sanitized_error: str | None,
    attributes: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "span_id": span_id,
        "parent_span_id": parent_span_id,
        "span_name": span_name,
        "span_type": span_type.value,
        "status": status.value,
        "start_time": _parse_datetime(start_time, "start_time", required=True).isoformat(),
        "end_time": (
            _parse_datetime(end_time, "end_time", required=False).isoformat()
            if end_time is not None
            else None
        ),
        "duration_ms": _normalize_float(duration_ms, 6),
        "provider": provider,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "estimated_cost": _normalize_float(estimated_cost, 8),
        "currency": currency,
        "time_to_first_token_ms": _normalize_float(time_to_first_token_ms, 6),
        "is_streaming": is_streaming,
        "finish_reason": finish_reason,
        "provider_request_id": provider_request_id,
        "usage_source": usage_source,
        "pricing_version": pricing_version,
        "error_type": error_type,
        "sanitized_error": sanitized_error,
        "attributes": attributes,
    }


def compute_canonical_trace_hash(
    *,
    trace_id: str,
    name: str | None,
    status: TraceStatus,
    start_time: datetime,
    end_time: datetime | None,
    duration_ms: float | None,
    environment: Environment,
    provenance: str,
    metadata: dict[str, Any] | None,
    spans: list[Span],
) -> str:
    """Compute a deterministic SHA-256 digest of a normalized trace and its spans.

    Canonicalization rules:
    - Timestamps are normalized to UTC ISO-8601 strings.
    - Dictionary keys (`metadata`, `attributes`) are sorted recursively via `sort_keys=True`.
    - Client-supplied `created_at` is excluded so retries serialized at different times match.
    - Spans are sorted by `span_id` so array order differences do not cause false conflicts.
    - Floats (`duration_ms`, `estimated_cost`) are rounded to avoid float drift.
    """
    canonical_spans = sorted(
        (
            _canonical_span_dict(
                span_id=s.span_id,
                parent_span_id=s.parent_span_id,
                span_name=s.span_name,
                span_type=s.span_type,
                status=s.status,
                start_time=s.start_time,
                end_time=s.end_time,
                duration_ms=s.duration_ms,
                provider=s.provider,
                model=s.model,
                input_tokens=s.input_tokens,
                output_tokens=s.output_tokens,
                total_tokens=s.total_tokens,
                estimated_cost=s.estimated_cost,
                currency=s.currency,
                time_to_first_token_ms=s.time_to_first_token_ms,
                is_streaming=s.is_streaming,
                finish_reason=s.finish_reason,
                provider_request_id=s.provider_request_id,
                usage_source=s.usage_source,
                pricing_version=s.pricing_version,
                error_type=s.error_type,
                sanitized_error=s.sanitized_error,
                attributes=s.attributes,
            )
            for s in spans
        ),
        key=lambda item: item["span_id"],
    )

    payload = {
        "trace_id": trace_id,
        "name": name,
        "status": status.value,
        "start_time": _parse_datetime(start_time, "start_time", required=True).isoformat(),
        "end_time": (
            _parse_datetime(end_time, "end_time", required=False).isoformat()
            if end_time is not None
            else None
        ),
        "duration_ms": _normalize_float(duration_ms, 6),
        "environment": environment.value,
        "provenance": provenance,
        "metadata": metadata,
        "spans": canonical_spans,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class TraceService:
    """Service for trace ingestion, span graph validation, and lifecycle management."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.trace_repo = TraceRepository(db)
        self.span_repo = SpanRepository(db)
        self.project_repo = ProjectRepository(db)
        self.audit_repo = AuditRepository(db)

    @staticmethod
    def _validate_span_graph(
        spans: list[Span],
        max_depth: int = MAX_SPAN_DEPTH,
        *,
        allow_external_parents: bool = False,
    ) -> None:
        """Validate the complete span DAG/forest iteratively in O(N) time and space.

        Supports multiple roots and arbitrary input order while rejecting:
        - self-referencing spans
        - missing or external parent references (unless allow_external_parents=True for OTLP)
        - cycles of any length (2-node or N-node)
        - hierarchies exceeding max_depth
        """
        if not spans:
            return

        span_ids: set[str] = {s.span_id for s in spans}
        children_by_parent: dict[str | None, list[str]] = {}

        for span in spans:
            parent_id = span.parent_span_id
            if parent_id is not None and parent_id not in span_ids:
                if not allow_external_parents:
                    raise ValidationError(
                        f"Span {span.span_id} references missing or external parent span"
                    )
                parent_id = None
            children_by_parent.setdefault(parent_id, []).append(span.span_id)

        roots = children_by_parent.get(None, [])
        if not roots:
            raise ValidationError("Cycle detected in span hierarchy: no root span found")

        stack: list[tuple[str, int]] = [(root_id, 1) for root_id in reversed(roots)]
        visited: set[str] = set()

        while stack:
            current_id, depth = stack.pop()
            if depth > max_depth:
                raise ValidationError(f"Span hierarchy exceeds maximum depth of {max_depth}")
            if current_id in visited:
                raise ValidationError("Cycle detected in span hierarchy")
            visited.add(current_id)

            for child_id in reversed(children_by_parent.get(current_id, [])):
                stack.append((child_id, depth + 1))

        if len(visited) != len(spans):
            raise ValidationError("Cycle detected in span hierarchy")

    def _build_validated_spans(
        self,
        trace_id: str,
        spans_data: list[dict[str, Any]],
        *,
        allow_external_parents: bool = False,
    ) -> list[Span]:
        """Validate all spans and their complete hierarchy before persisting any records."""
        seen_span_ids: set[str] = set()
        spans: list[Span] = []

        for idx, span_data in enumerate(spans_data):
            if not isinstance(span_data, dict):
                raise ValidationError(f"Span at index {idx} must be an object")

            span_id = _parse_uuid(span_data.get("span_id"), f"spans[{idx}].span_id")
            if span_id in seen_span_ids:
                raise ValidationError(f"Duplicate span_id in trace payload: {span_id}")
            seen_span_ids.add(span_id)

            span_trace_id = span_data.get("trace_id")
            if span_trace_id is not None:
                parsed_span_trace_id = _parse_uuid(span_trace_id, f"spans[{idx}].trace_id")
                if parsed_span_trace_id != trace_id:
                    raise ValidationError(
                        f"Span {span_id} trace_id does not match trace {trace_id}"
                    )

            raw_parent_id = span_data.get("parent_span_id")
            parent_span_id = (
                _parse_uuid(raw_parent_id, f"spans[{idx}].parent_span_id")
                if raw_parent_id is not None
                else None
            )
            if parent_span_id == span_id:
                raise ValidationError(f"Span {span_id} cannot reference itself as parent")

            span_name = span_data.get("span_name")
            if not isinstance(span_name, str) or not span_name.strip():
                raise ValidationError(f"spans[{idx}].span_name must be a non-empty string")

            span_type = _parse_enum(
                SpanType,
                span_data.get("span_type"),
                f"spans[{idx}].span_type",
                default=SpanType.CUSTOM,
            )
            span_status = _parse_enum(
                TraceStatus,
                span_data.get("status"),
                f"spans[{idx}].status",
                default=TraceStatus.CREATED,
            )

            span_start = _parse_datetime(
                span_data.get("start_time"), f"spans[{idx}].start_time", required=True
            )
            span_end = _parse_datetime(
                span_data.get("end_time"), f"spans[{idx}].end_time", required=False
            )

            if span_end is not None and span_end < span_start:
                raise ValidationError(f"spans[{idx}].end_time cannot be earlier than start_time")

            duration_ms = span_data.get("duration_ms")
            if duration_ms is not None:
                try:
                    duration_ms = float(duration_ms)
                except (TypeError, ValueError) as exc:
                    raise ValidationError(f"Invalid duration_ms for span {span_id}") from exc
                if duration_ms < 0:
                    raise ValidationError(f"duration_ms cannot be negative for span {span_id}")
            elif span_end is not None:
                duration_ms = (span_end - span_start).total_seconds() * 1000.0

            currency = span_data.get("currency", "USD")
            if not isinstance(currency, str) or len(currency) != 3:
                raise ValidationError(f"Invalid currency for span {span_id}")

            for token_field in ("input_tokens", "output_tokens", "total_tokens"):
                val = span_data.get(token_field)
                if val is not None and (
                    not isinstance(val, int) or isinstance(val, bool) or val < 0
                ):
                    raise ValidationError(f"{token_field} must be a non-negative integer")

            estimated_cost = span_data.get("estimated_cost")
            if estimated_cost is not None:
                try:
                    estimated_cost = float(estimated_cost)
                except (TypeError, ValueError) as exc:
                    raise ValidationError(f"Invalid estimated_cost for span {span_id}") from exc
                if estimated_cost < 0:
                    raise ValidationError("estimated_cost cannot be negative")

            ttft_ms = span_data.get("time_to_first_token_ms")
            if ttft_ms is not None:
                try:
                    ttft_ms = float(ttft_ms)
                except (TypeError, ValueError) as exc:
                    raise ValidationError(
                        f"Invalid time_to_first_token_ms for span {span_id}"
                    ) from exc
                if ttft_ms < 0:
                    raise ValidationError(
                        f"time_to_first_token_ms cannot be negative for span {span_id}"
                    )

            is_streaming = span_data.get("is_streaming")
            if is_streaming is not None and not isinstance(is_streaming, bool):
                raise ValidationError(f"spans[{idx}].is_streaming must be a boolean")

            attributes = span_data.get("attributes")
            validate_span_attributes(attributes, idx)

            for txt_field, max_len in (
                ("span_name", min(255, settings.MAX_STRING_LENGTH)),
                ("provider", 100),
                ("model", 100),
                ("finish_reason", 64),
                ("provider_request_id", 128),
                ("usage_source", 32),
                ("pricing_version", 64),
                ("error_type", 255),
                ("sanitized_error", settings.MAX_STRING_LENGTH),
            ):
                txt_val = span_data.get(txt_field)
                if isinstance(txt_val, str) and len(txt_val) > max_len:
                    raise ValidationError(
                        f"spans[{idx}].{txt_field} exceeds maximum length of {max_len}"
                    )

            spans.append(
                Span(
                    span_id=span_id,
                    trace_id=trace_id,
                    parent_span_id=parent_span_id,
                    span_name=span_name,
                    span_type=span_type,
                    status=span_status,
                    start_time=span_start,
                    end_time=span_end,
                    duration_ms=duration_ms,
                    provider=span_data.get("provider"),
                    model=span_data.get("model"),
                    input_tokens=span_data.get("input_tokens"),
                    output_tokens=span_data.get("output_tokens"),
                    total_tokens=span_data.get("total_tokens"),
                    estimated_cost=estimated_cost,
                    currency=currency,
                    time_to_first_token_ms=ttft_ms,
                    is_streaming=is_streaming,
                    finish_reason=span_data.get("finish_reason"),
                    provider_request_id=span_data.get("provider_request_id"),
                    usage_source=span_data.get("usage_source"),
                    pricing_version=span_data.get("pricing_version"),
                    error_type=span_data.get("error_type"),
                    sanitized_error=span_data.get("sanitized_error"),
                    attributes=attributes,
                )
            )

        self._validate_span_graph(
            spans,
            max_depth=settings.MAX_SPAN_DEPTH,
            allow_external_parents=allow_external_parents,
        )
        return spans

    async def ingest_otlp_traces(
        self,
        project_id: uuid.UUID,
        decoded_traces: list[Any],
        *,
        org_id: uuid.UUID | None = None,
    ) -> dict[str, int]:
        """Ingest OTLP decoded traces supporting multi-service distributed span merging."""
        normalized_project_id = _parse_uuid(project_id, "project_id")
        accepted_spans = 0
        duplicate_spans = 0
        traces_affected = 0

        for item in decoded_traces:
            trace_id = _parse_uuid(item.trace_id, "trace_id")
            status = _parse_enum(TraceStatus, item.status, "status", default=TraceStatus.ENDED)
            environment = _parse_enum(
                Environment, item.environment, "environment", default=Environment.DEVELOPMENT
            )
            spans = self._build_validated_spans(
                trace_id,
                item.spans,
                allow_external_parents=True,
            )
            if len(spans) > settings.MAX_SPANS_PER_TRACE:
                raise ValidationError(
                    f"OTLP trace {trace_id} exceeds max spans limit "
                    f"({settings.MAX_SPANS_PER_TRACE})"
                )

            try:
                bind = self.db.get_bind()
                dialect_name = bind.dialect.name if bind is not None else "postgresql"
                canonical_hash = compute_canonical_trace_hash(
                    trace_id=trace_id,
                    name=item.name,
                    status=status,
                    start_time=item.start_time,
                    end_time=item.end_time,
                    duration_ms=item.duration_ms,
                    environment=environment,
                    provenance="user_submitted",
                    metadata=item.metadata,
                    spans=spans,
                )

                inserted_trace_id: str | None = None
                if dialect_name == "postgresql":
                    stmt = (
                        pg_insert(Trace)
                        .values(
                            trace_id=trace_id,
                            project_id=normalized_project_id,
                            name=item.name,
                            status=status,
                            start_time=item.start_time,
                            end_time=item.end_time,
                            duration_ms=item.duration_ms,
                            environment=environment,
                            provenance="user_submitted",
                            trace_metadata=item.metadata,
                            payload_hash=canonical_hash,
                        )
                        .on_conflict_do_nothing(index_elements=[Trace.trace_id])
                        .returning(Trace.trace_id)
                    )
                    inserted_trace_id = (await self.db.execute(stmt)).scalar_one_or_none()
                else:
                    existing_check = await self.trace_repo.get_by_id_unscoped(trace_id)
                    if existing_check is None:
                        self.db.add(
                            Trace(
                                trace_id=trace_id,
                                project_id=normalized_project_id,
                                name=item.name,
                                status=status,
                                start_time=item.start_time,
                                end_time=item.end_time,
                                duration_ms=item.duration_ms,
                                environment=environment,
                                provenance="user_submitted",
                                trace_metadata=item.metadata,
                                payload_hash=canonical_hash,
                            )
                        )
                        await self.db.flush()
                        inserted_trace_id = trace_id

                if inserted_trace_id is None:
                    existing_trace = await self.trace_repo.get_by_id_unscoped(trace_id)
                    if existing_trace is None:
                        await self.db.rollback()
                        raise ConflictError("OTLP trace ingestion conflict")
                    if str(existing_trace.project_id) != normalized_project_id:
                        await self.db.rollback()
                        raise ConflictError("Trace ID belongs to another project")

                    existing_ids = {s.span_id for s in (existing_trace.spans or [])}
                    new_spans = [s for s in spans if s.span_id not in existing_ids]
                    dup_count = len(spans) - len(new_spans)
                    duplicate_spans += dup_count
                    if new_spans:
                        self.db.add_all(new_spans)
                        if status == TraceStatus.ERROR:
                            existing_trace.status = TraceStatus.ERROR
                        if item.start_time < existing_trace.start_time:
                            existing_trace.start_time = item.start_time
                        if item.end_time is not None and (
                            existing_trace.end_time is None
                            or item.end_time > existing_trace.end_time
                        ):
                            existing_trace.end_time = item.end_time
                        if existing_trace.end_time is not None:
                            existing_trace.duration_ms = round(
                                (
                                    existing_trace.end_time - existing_trace.start_time
                                ).total_seconds()
                                * 1000.0,
                                4,
                            )
                        merged_meta = dict(existing_trace.trace_metadata or {})
                        services = list(merged_meta.get("services") or [])
                        for svc in item.metadata.get("services") or []:
                            if svc not in services:
                                services.append(svc)
                        merged_meta["services"] = services
                        existing_trace.trace_metadata = merged_meta
                        accepted_spans += len(new_spans)
                        traces_affected += 1
                    await self.db.commit()
                    if new_spans:
                        SPANS_INGESTED_TOTAL.inc(len(new_spans))
                    if dup_count:
                        TRACES_INGESTED_TOTAL.labels(outcome="duplicate", source="otlp").inc()
                    if new_spans:
                        TRACES_INGESTED_TOTAL.labels(outcome="accepted", source="otlp").inc()
                else:
                    if spans:
                        self.db.add_all(spans)
                        await self.db.flush()
                    resolved_org_id = str(org_id) if org_id is not None else None
                    if resolved_org_id is None and bind is not None:
                        project = await self.project_repo.get_by_id(
                            uuid.UUID(normalized_project_id)
                        )
                        if project is not None:
                            resolved_org_id = str(project.org_id)
                    if resolved_org_id is not None:
                        req_id = request_id_var.get()
                        job_id = str(uuid.uuid4())
                        self.db.add(
                            BackgroundJob(
                                id=job_id,
                                org_id=resolved_org_id,
                                project_id=normalized_project_id,
                                trace_id=trace_id,
                                job_type="trace.process",
                                status=JobStatus.PENDING,
                                max_attempts=settings.WORKER_MAX_ATTEMPTS,
                                idempotency_key=f"trace.process:{trace_id}",
                                correlation_id=req_id,
                                job_metadata={
                                    "trace_id": trace_id,
                                    "project_id": normalized_project_id,
                                    "span_count": len(spans),
                                    "source": "otlp",
                                },
                            )
                        )
                        self.db.add(
                            OutboxEvent(
                                id=str(uuid.uuid4()),
                                job_id=job_id,
                                task_name="app.workers.tasks.process_trace_job",
                                payload={
                                    "job_id": job_id,
                                    "trace_id": trace_id,
                                    "project_id": normalized_project_id,
                                    "org_id": resolved_org_id,
                                    "correlation_id": req_id,
                                },
                                status=OutboxStatus.PENDING,
                            )
                        )
                    await self.db.commit()
                    accepted_spans += len(spans)
                    traces_affected += 1
                    TRACES_INGESTED_TOTAL.labels(outcome="accepted", source="otlp").inc()
                    if spans:
                        SPANS_INGESTED_TOTAL.inc(len(spans))
            except ConflictError:
                raise
            except Exception:
                await self.db.rollback()
                raise

        return {
            "accepted_spans": accepted_spans,
            "duplicate_spans": duplicate_spans,
            "traces_affected": traces_affected,
        }

    async def ingest_trace_with_status(
        self,
        project_id: uuid.UUID,
        trace_data: dict[str, Any],
        *,
        org_id: uuid.UUID | None = None,
        source: str = "api",
    ) -> tuple[Trace, str]:
        """Atomically validate and ingest a trace with idempotent conflict checking
        and transactional background job + outbox persistence.

        Returns:
            Tuple of (persisted Trace, outcome) where outcome is "accepted" or "duplicate".
        """
        validate_trace_resource_limits(trace_data)
        normalized_project_id = _parse_uuid(project_id, "project_id")
        trace_id = _parse_uuid(trace_data.get("trace_id"), "trace_id")
        name = trace_data.get("name")
        start_time = _parse_datetime(trace_data.get("start_time"), "start_time", required=True)
        end_time = _parse_datetime(trace_data.get("end_time"), "end_time", required=False)

        if end_time is not None and end_time < start_time:
            raise ValidationError("Trace end_time cannot be earlier than start_time")

        duration_ms = trace_data.get("duration_ms")
        if duration_ms is not None:
            try:
                duration_ms = float(duration_ms)
            except (TypeError, ValueError) as exc:
                raise ValidationError("Invalid duration_ms for trace") from exc
            if duration_ms < 0:
                raise ValidationError("Trace duration_ms cannot be negative")
        elif end_time is not None:
            duration_ms = (end_time - start_time).total_seconds() * 1000.0

        status = _parse_enum(
            TraceStatus, trace_data.get("status"), "status", default=TraceStatus.CREATED
        )
        environment = _parse_enum(
            Environment,
            trace_data.get("environment"),
            "environment",
            default=Environment.DEVELOPMENT,
        )
        provenance = _parse_provenance(trace_data.get("provenance"))
        metadata = trace_data.get("metadata")
        if metadata is not None and not isinstance(metadata, dict):
            raise ValidationError("Trace metadata must be an object")

        spans_data = trace_data.get("spans", [])
        if not isinstance(spans_data, list):
            raise ValidationError("Trace spans must be a list")

        is_distributed = isinstance(metadata, dict) and metadata.get("distributed_trace") is True
        spans = self._build_validated_spans(
            trace_id,
            spans_data,
            allow_external_parents=is_distributed,
        )
        canonical_hash = compute_canonical_trace_hash(
            trace_id=trace_id,
            name=name,
            status=status,
            start_time=start_time,
            end_time=end_time,
            duration_ms=duration_ms,
            environment=environment,
            provenance=provenance,
            metadata=metadata,
            spans=spans,
        )

        try:
            bind = self.db.get_bind()
            dialect_name = bind.dialect.name if bind is not None else "postgresql"

            inserted_trace_id: str | None = None
            if dialect_name == "postgresql":
                stmt = (
                    pg_insert(Trace)
                    .values(
                        trace_id=trace_id,
                        project_id=normalized_project_id,
                        name=name,
                        status=status,
                        start_time=start_time,
                        end_time=end_time,
                        duration_ms=duration_ms,
                        environment=environment,
                        provenance=provenance,
                        trace_metadata=metadata,
                        payload_hash=canonical_hash,
                    )
                    .on_conflict_do_nothing(index_elements=[Trace.trace_id])
                    .returning(Trace.trace_id)
                )
                insert_result = await self.db.execute(stmt)
                inserted_trace_id = insert_result.scalar_one_or_none()
            else:
                existing = await self.trace_repo.get_by_id_unscoped(trace_id)
                if existing is None:
                    trace_obj = Trace(
                        trace_id=trace_id,
                        project_id=normalized_project_id,
                        name=name,
                        status=status,
                        start_time=start_time,
                        end_time=end_time,
                        duration_ms=duration_ms,
                        environment=environment,
                        provenance=provenance,
                        trace_metadata=metadata,
                        payload_hash=canonical_hash,
                    )
                    self.db.add(trace_obj)
                    await self.db.flush()
                    inserted_trace_id = trace_id

            if inserted_trace_id is None:
                existing_trace = await self.trace_repo.get_by_id_unscoped(trace_id)
                if existing_trace is None:
                    await self.db.rollback()
                    raise ConflictError("Trace ingestion conflicted with an existing record")
                if str(existing_trace.project_id) != normalized_project_id:
                    await self.db.rollback()
                    raise ConflictError("Trace ID already exists")

                if (
                    is_distributed
                    and isinstance(existing_trace.trace_metadata, dict)
                    and existing_trace.trace_metadata.get("distributed_trace") is True
                ):
                    existing_ids = {s.span_id for s in (existing_trace.spans or [])}
                    new_spans = [s for s in spans if s.span_id not in existing_ids]
                    if new_spans:
                        self.db.add_all(new_spans)
                        if status == TraceStatus.ERROR:
                            existing_trace.status = TraceStatus.ERROR
                        if end_time is not None and (
                            existing_trace.end_time is None or end_time > existing_trace.end_time
                        ):
                            existing_trace.end_time = end_time
                            existing_trace.duration_ms = round(
                                (
                                    existing_trace.end_time - existing_trace.start_time
                                ).total_seconds()
                                * 1000.0,
                                4,
                            )
                        await self.db.commit()
                        TRACES_INGESTED_TOTAL.labels(outcome="accepted", source=source).inc()
                        SPANS_INGESTED_TOTAL.inc(len(new_spans))
                        reloaded = await self.trace_repo.get_by_id_with_spans(
                            trace_id, uuid.UUID(normalized_project_id)
                        )
                        return reloaded or existing_trace, "accepted"
                    await self.db.commit()
                    TRACES_INGESTED_TOTAL.labels(outcome="duplicate", source=source).inc()
                    return existing_trace, "duplicate"

                existing_hash = existing_trace.payload_hash or compute_canonical_trace_hash(
                    trace_id=existing_trace.trace_id,
                    name=existing_trace.name,
                    status=existing_trace.status,
                    start_time=existing_trace.start_time,
                    end_time=existing_trace.end_time,
                    duration_ms=existing_trace.duration_ms,
                    environment=existing_trace.environment,
                    provenance=existing_trace.provenance,
                    metadata=existing_trace.trace_metadata,
                    spans=list(existing_trace.spans or []),
                )
                if not secrets.compare_digest(existing_hash, canonical_hash):
                    await self.db.rollback()
                    TRACES_INGESTED_TOTAL.labels(outcome="conflict", source=source).inc()
                    raise ConflictError("Conflicting trace payload for existing trace_id")

                await self.db.commit()
                TRACES_INGESTED_TOTAL.labels(outcome="duplicate", source=source).inc()
                return existing_trace, "duplicate"

            if spans:
                self.db.add_all(spans)
                await self.db.flush()

            resolved_org_id = str(org_id) if org_id is not None else None
            if resolved_org_id is None and bind is not None:
                project = await self.project_repo.get_by_id(uuid.UUID(normalized_project_id))
                if project is not None:
                    resolved_org_id = str(project.org_id)

            if resolved_org_id is not None:
                req_id = request_id_var.get()
                job_id = str(uuid.uuid4())
                self.db.add(
                    BackgroundJob(
                        id=job_id,
                        org_id=resolved_org_id,
                        project_id=normalized_project_id,
                        trace_id=trace_id,
                        job_type="trace.process",
                        status=JobStatus.PENDING,
                        max_attempts=settings.WORKER_MAX_ATTEMPTS,
                        idempotency_key=f"trace.process:{trace_id}",
                        correlation_id=req_id,
                        job_metadata={
                            "trace_id": trace_id,
                            "project_id": normalized_project_id,
                            "span_count": len(spans),
                        },
                    )
                )
                self.db.add(
                    OutboxEvent(
                        id=str(uuid.uuid4()),
                        job_id=job_id,
                        task_name="app.workers.tasks.process_trace_job",
                        payload={
                            "job_id": job_id,
                            "trace_id": trace_id,
                            "project_id": normalized_project_id,
                            "org_id": resolved_org_id,
                            "correlation_id": req_id,
                        },
                        status=OutboxStatus.PENDING,
                    )
                )

            await self.db.commit()
            TRACES_INGESTED_TOTAL.labels(outcome="accepted", source=source).inc()
            if spans:
                SPANS_INGESTED_TOTAL.inc(len(spans))
            persisted = await self.trace_repo.get_by_id_with_spans(
                trace_id, uuid.UUID(normalized_project_id)
            )
            if persisted is None:
                raise RuntimeError("Failed to reload persisted trace")
            return persisted, "accepted"
        except ConflictError:
            raise
        except IntegrityError as exc:
            await self.db.rollback()
            logger.warning(
                "Trace ingestion integrity conflict [%s] trace_id=%s: %s",
                request_id_var.get(),
                trace_id,
                redact_sensitive_text(str(getattr(exc, "orig", exc))),
            )
            raise ConflictError("Trace ingestion conflicted with an existing record") from exc
        except SQLAlchemyError as exc:
            await self.db.rollback()
            logger.error(
                "Trace ingestion database error [%s] trace_id=%s: %s",
                request_id_var.get(),
                trace_id,
                redact_sensitive_text(str(exc)),
            )
            raise
        except Exception:
            await self.db.rollback()
            raise

    async def ingest_trace(
        self,
        project_id: uuid.UUID,
        trace_data: dict[str, Any],
        *,
        org_id: uuid.UUID | None = None,
        source: str = "api",
    ) -> Trace:
        """Atomically validate and ingest a trace with all its spans."""
        trace, _ = await self.ingest_trace_with_status(
            project_id, trace_data, org_id=org_id, source=source
        )
        return trace

    async def finalize_trace(self, trace_id: str, project_id: uuid.UUID) -> Trace | None:
        """Mark trace as ended within the authorized project."""
        return await self.trace_repo.finalize(trace_id=trace_id, project_id=project_id)

    async def get_trace(self, trace_id: str, project_id: uuid.UUID) -> Trace | None:
        """Get a trace with its spans."""
        return await self.trace_repo.get_by_id_with_spans(trace_id, project_id)

    async def list_spans(self, trace_id: str, project_id: uuid.UUID) -> list[Span] | None:
        """Get all spans for a trace within a project, or None if trace does not exist."""
        trace = await self.trace_repo.get_by_id(trace_id, project_id)
        if not trace:
            return None
        return await self.span_repo.list_by_trace(trace_id, project_id)

    async def list_traces(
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
    ) -> dict:
        """List traces for a project with pagination, filtering, sorting, and span summaries."""
        traces, total = await self.trace_repo.list(
            project_id,
            limit=limit,
            offset=offset,
            status=status,
            search=search,
            start_date=start_date,
            end_date=end_date,
            model=model,
            provider=provider,
            provenance=provenance,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        summaries = await self.trace_repo.get_span_summaries([t.trace_id for t in traces])

        result = []
        for t in traces:
            summary = summaries.get(t.trace_id, {})
            result.append(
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
                    "span_count": summary.get("span_count", 0),
                    "input_tokens": summary.get("input_tokens"),
                    "output_tokens": summary.get("output_tokens"),
                    "total_tokens": summary.get("total_tokens"),
                    "cost_by_currency": summary.get("cost_by_currency", {}),
                    "models": summary.get("models", []),
                    "providers": summary.get("providers", []),
                }
            )
        return {
            "data": result,
            "meta": {
                "total": total,
                "page": offset // limit + 1,
                "page_size": limit,
                "has_next": offset + limit < total,
                "has_prev": offset > 0,
            },
        }

    async def get_trace_tree(self, trace_id: str, project_id: uuid.UUID) -> dict | None:
        """Get trace with hierarchical span structure built iteratively in O(N log N)."""
        trace = await self.trace_repo.get_by_id_with_spans(trace_id, project_id)
        if not trace:
            return None

        def build_span_tree_iterative(spans: list[Span]) -> list[dict]:
            if not spans:
                return []

            sorted_spans = sorted(spans, key=lambda item: (item.start_time, item.span_id))
            node_map: dict[str, dict[str, Any]] = {}
            for span in sorted_spans:
                if span.span_id in node_map:
                    continue
                node_map[span.span_id] = {
                    "span_id": span.span_id,
                    "parent_span_id": span.parent_span_id,
                    "span_name": span.span_name,
                    "span_type": span.span_type,
                    "status": span.status,
                    "start_time": span.start_time,
                    "end_time": span.end_time,
                    "duration_ms": span.duration_ms,
                    "provider": span.provider,
                    "model": span.model,
                    "input_tokens": span.input_tokens,
                    "output_tokens": span.output_tokens,
                    "total_tokens": span.total_tokens,
                    "estimated_cost": span.estimated_cost,
                    "currency": span.currency,
                    "time_to_first_token_ms": span.time_to_first_token_ms,
                    "is_streaming": span.is_streaming,
                    "finish_reason": span.finish_reason,
                    "provider_request_id": span.provider_request_id,
                    "usage_source": span.usage_source,
                    "pricing_version": span.pricing_version,
                    "error_type": span.error_type,
                    "sanitized_error": span.sanitized_error,
                    "attributes": span.attributes,
                    "children": [],
                }

            roots: list[dict[str, Any]] = []
            attached: set[str] = set()
            for span in sorted_spans:
                if span.span_id in attached:
                    continue
                attached.add(span.span_id)
                node = node_map[span.span_id]
                parent_id = span.parent_span_id
                if parent_id is not None and parent_id != span.span_id and parent_id in node_map:
                    node_map[parent_id]["children"].append(node)
                else:
                    roots.append(node)

            return roots

        span_list = list(trace.spans or [])
        span_tree = build_span_tree_iterative(span_list) if span_list else []

        input_vals = [s.input_tokens for s in span_list if s.input_tokens is not None]
        output_vals = [s.output_tokens for s in span_list if s.output_tokens is not None]
        total_vals = [s.total_tokens for s in span_list if s.total_tokens is not None]
        cost_by_currency: dict[str, float] = {}
        first_error: str | None = None
        for s in span_list:
            if s.estimated_cost is not None:
                cur = s.currency or "USD"
                cost_by_currency[cur] = cost_by_currency.get(cur, 0.0) + float(s.estimated_cost)
            if first_error is None and s.sanitized_error:
                first_error = s.sanitized_error

        return {
            "trace_id": trace.trace_id,
            "project_id": trace.project_id,
            "name": trace.name,
            "status": trace.status,
            "start_time": trace.start_time,
            "end_time": trace.end_time,
            "duration_ms": trace.duration_ms,
            "environment": trace.environment,
            "provenance": trace.provenance,
            "metadata": trace.trace_metadata,
            "created_at": trace.created_at,
            "span_count": len(span_list),
            "input_tokens": sum(input_vals) if input_vals else None,
            "output_tokens": sum(output_vals) if output_vals else None,
            "total_tokens": sum(total_vals) if total_vals else None,
            "cost_by_currency": cost_by_currency,
            "sanitized_error": first_error,
            "spans": span_tree,
        }
