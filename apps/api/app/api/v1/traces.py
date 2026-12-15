"""Trace ingestion and management endpoints with rate limiting and resource limits."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import (
    require_api_key_project,
    require_project_read_access,
    require_project_write_access,
)
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.limits import get_ingest_semaphore
from app.core.rate_limiter import check_rate_limit
from app.middleware import redact_sensitive_text, request_id_var
from app.models import Project, Span, Trace
from app.schemas import (
    BatchTraceIngestionRequest,
    BatchTraceIngestionResponse,
    BatchTraceItemResult,
    BatchTraceOutcomeStatus,
    SpanResponse,
    TraceCreate,
    TraceListResponse,
    TraceResponse,
    TraceTreeResponse,
)
from app.schemas import (
    TraceStatus as TraceStatusEnum,
)
from app.services.otlp import parse_otlp_payload
from app.services.project import ProjectService
from app.services.trace import TraceService

logger = logging.getLogger(__name__)
router = APIRouter()

# OTLP protobuf imports for type hints


# OTLP payload models and parsing functions


def get_trace_service(db: Annotated[AsyncSession, Depends(get_db)]) -> TraceService:
    """Dependency to get TraceService."""
    return TraceService(db)


def trace_to_response(trace: Trace) -> TraceResponse:
    """Serialize a Trace ORM object to TraceResponse."""
    return TraceResponse(
        trace_id=trace.trace_id,
        project_id=trace.project_id,
        name=trace.name,
        status=trace.status,
        start_time=trace.start_time,
        end_time=trace.end_time,
        duration_ms=trace.duration_ms,
        environment=trace.environment,
        provenance=trace.provenance,
        metadata=trace.trace_metadata,
        created_at=trace.created_at,
    )


def span_to_response(span: Span) -> SpanResponse:
    """Serialize a Span ORM object to SpanResponse."""
    return SpanResponse(
        span_id=span.span_id,
        trace_id=span.trace_id,
        parent_span_id=span.parent_span_id,
        span_name=span.span_name,
        span_type=span.span_type,
        status=span.status,
        start_time=span.start_time,
        end_time=span.end_time,
        duration_ms=span.duration_ms,
        provider=span.provider,
        model=span.model,
        input_tokens=span.input_tokens,
        output_tokens=span.output_tokens,
        total_tokens=span.total_tokens,
        estimated_cost=span.estimated_cost,
        currency=span.currency,
        time_to_first_token_ms=span.time_to_first_token_ms,
        is_streaming=span.is_streaming,
        finish_reason=span.finish_reason,
        provider_request_id=span.provider_request_id,
        usage_source=span.usage_source,
        pricing_version=span.pricing_version,
        error_type=span.error_type,
        sanitized_error=span.sanitized_error,
        attributes=span.attributes,
    )


def parse_trace_status_filter(status_str: str | None) -> TraceStatusEnum | None:
    """Validate optional trace status filter."""
    if not status_str:
        return None
    try:
        return TraceStatusEnum(status_str.lower())
    except ValueError as exc:
        raise ValidationError(f"Invalid trace status filter: {status_str}") from exc


async def _enforce_ingest_body_size(request: Request) -> None:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > settings.MAX_INGEST_BODY_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="Ingestion payload exceeds maximum body size limit",
                )
        except ValueError:
            pass
    raw_body = await request.body()
    if len(raw_body) > settings.MAX_INGEST_BODY_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Ingestion payload exceeds maximum body size limit",
        )


@router.post("/", response_model=TraceResponse, status_code=status.HTTP_201_CREATED)
async def ingest_trace(
    request: Request,
    response: Response,
    _body_limit: Annotated[None, Depends(_enforce_ingest_body_size)],
    trace_data: TraceCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    project_id: Annotated[uuid.UUID, Depends(require_api_key_project)],
):
    """Ingest a single trace using project API key authentication."""
    await check_rate_limit(request, response, "trace_ingest")

    org_id_raw = getattr(request.state, "org_id", None)
    if org_id_raw:
        org_uuid = uuid.UUID(str(org_id_raw))
    else:
        project_service = ProjectService(db)
        project = await project_service.get_project(project_id)
        if not project:
            raise NotFoundError("Project not found")
        org_uuid = uuid.UUID(str(project.org_id))

    sem = get_ingest_semaphore()
    try:
        await asyncio.wait_for(sem.acquire(), timeout=2.0)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Ingestion concurrency limit reached; retry shortly",
            headers={"Retry-After": "1"},
        ) from exc

    try:
        trace_service = get_trace_service(db)
        trace = await trace_service.ingest_trace(
            project_id=project_id,
            trace_data=trace_data.model_dump(exclude_none=True),
            org_id=org_uuid,
            source="api",
        )
        return trace_to_response(trace)
    finally:
        sem.release()


@router.post(
    "/batch",
    response_model=BatchTraceIngestionResponse,
    status_code=status.HTTP_200_OK,
    summary="Batch ingest traces with explicit per-trace outcomes",
    description=(
        "Validates and ingests each trace independently within its own atomic transaction. "
        "Returns per-trace statuses (`accepted`, `duplicate`, `rejected`, `retryable`) so "
        "valid traces are never discarded due to unrelated invalid items in the same batch."
    ),
)
async def ingest_traces_batch(
    http_request: Request,
    response: Response,
    _body_limit: Annotated[None, Depends(_enforce_ingest_body_size)],
    request: BatchTraceIngestionRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    project_id: Annotated[uuid.UUID, Depends(require_api_key_project)],
):
    """Ingest multiple traces with explicit per-trace outcomes."""
    if len(request.traces) > settings.MAX_BATCH_TRACES:
        raise ValidationError(f"Batch size exceeds maximum of {settings.MAX_BATCH_TRACES} traces")
    await check_rate_limit(http_request, response, "batch_ingest")

    org_id_raw = getattr(http_request.state, "org_id", None)
    if org_id_raw:
        org_uuid = uuid.UUID(str(org_id_raw))
    else:
        project_service = ProjectService(db)
        project = await project_service.get_project(project_id)
        if not project:
            raise NotFoundError("Project not found")
        org_uuid = uuid.UUID(str(project.org_id))

    sem = get_ingest_semaphore()
    try:
        await asyncio.wait_for(sem.acquire(), timeout=2.0)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Ingestion concurrency limit reached; retry shortly",
            headers={"Retry-After": "1"},
        ) from exc

    try:
        trace_service = get_trace_service(db)
        results: list[BatchTraceItemResult] = []
        accepted = 0
        duplicates = 0
        rejected = 0
        retryable = 0

        for idx, raw_trace in enumerate(request.traces):
            raw_trace_id = (
                str(raw_trace.get("trace_id"))
                if isinstance(raw_trace, dict) and raw_trace.get("trace_id") is not None
                else None
            )
            try:
                validated = TraceCreate.model_validate(raw_trace)
            except PydanticValidationError as exc:
                rejected += 1
                first_msg = (
                    exc.errors()[0].get("msg", "Invalid trace schema")
                    if exc.errors()
                    else "Invalid trace schema"
                )
                results.append(
                    BatchTraceItemResult(
                        index=idx,
                        trace_id=raw_trace_id,
                        status=BatchTraceOutcomeStatus.REJECTED,
                        http_status=422,
                        detail=first_msg,
                    )
                )
                continue

            try:
                persisted, outcome = await trace_service.ingest_trace_with_status(
                    project_id=project_id,
                    trace_data=validated.model_dump(exclude_none=True),
                    org_id=org_uuid,
                    source="batch",
                )
                if outcome == "duplicate":
                    duplicates += 1
                    results.append(
                        BatchTraceItemResult(
                            index=idx,
                            trace_id=persisted.trace_id,
                            status=BatchTraceOutcomeStatus.DUPLICATE,
                            http_status=200,
                        )
                    )
                else:
                    accepted += 1
                    results.append(
                        BatchTraceItemResult(
                            index=idx,
                            trace_id=persisted.trace_id,
                            status=BatchTraceOutcomeStatus.ACCEPTED,
                            http_status=201,
                        )
                    )
            except ValidationError as exc:
                rejected += 1
                results.append(
                    BatchTraceItemResult(
                        index=idx,
                        trace_id=validated.trace_id,
                        status=BatchTraceOutcomeStatus.REJECTED,
                        http_status=422,
                        detail=exc.message,
                    )
                )
            except ConflictError as exc:
                rejected += 1
                results.append(
                    BatchTraceItemResult(
                        index=idx,
                        trace_id=validated.trace_id,
                        status=BatchTraceOutcomeStatus.REJECTED,
                        http_status=409,
                        detail=exc.message,
                    )
                )
            except OperationalError as exc:
                await db.rollback()
                logger.error(
                    "Transient database error during batch trace ingestion [%s] index=%d: %s",
                    request_id_var.get(),
                    idx,
                    redact_sensitive_text(str(getattr(exc, "orig", exc))),
                )
                retryable += 1
                results.append(
                    BatchTraceItemResult(
                        index=idx,
                        trace_id=validated.trace_id,
                        status=BatchTraceOutcomeStatus.RETRYABLE,
                        http_status=503,
                        detail="Temporary storage error; retry trace",
                    )
                )
            except SQLAlchemyError as exc:
                await db.rollback()
                logger.error(
                    "Database error during batch trace ingestion [%s] index=%d: %s",
                    request_id_var.get(),
                    idx,
                    redact_sensitive_text(str(exc)),
                )
                retryable += 1
                results.append(
                    BatchTraceItemResult(
                        index=idx,
                        trace_id=validated.trace_id,
                        status=BatchTraceOutcomeStatus.RETRYABLE,
                        http_status=503,
                        detail="Temporary storage error; retry trace",
                    )
                )

        return BatchTraceIngestionResponse(
            accepted=accepted,
            duplicates=duplicates,
            rejected=rejected,
            retryable=retryable,
            results=results,
        )
    finally:
        sem.release()


@router.post(
    "/otlp",
    status_code=status.HTTP_200_OK,
    summary="Ingest OpenTelemetry traces via OTLP/HTTP JSON or protobuf",
)
async def ingest_otlp_traces(
    request: Request,
    response: Response,
    _body_limit: Annotated[None, Depends(_enforce_ingest_body_size)],
    db: Annotated[AsyncSession, Depends(get_db)],
    project_id: Annotated[uuid.UUID, Depends(require_api_key_project)],
):
    """Ingest OTLP/HTTP JSON (`application/json`) or protobuf (`application/x-protobuf`) spans."""
    await check_rate_limit(request, response, "trace_ingest")
    raw_body = await request.body()
    content_type = request.headers.get("content-type", "application/json")
    decoded_traces = parse_otlp_payload(raw_body, content_type=content_type)

    org_id_raw = getattr(request.state, "org_id", None)
    if org_id_raw:
        org_uuid = uuid.UUID(str(org_id_raw))
    else:
        project_service = ProjectService(db)
        project = await project_service.get_project(project_id)
        if not project:
            raise NotFoundError("Project not found")
        org_uuid = uuid.UUID(str(project.org_id))

    sem = get_ingest_semaphore()
    try:
        await asyncio.wait_for(sem.acquire(), timeout=2.0)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Ingestion concurrency limit reached; retry shortly",
            headers={"Retry-After": "1"},
        ) from exc

    try:
        trace_service = get_trace_service(db)
        summary = await trace_service.ingest_otlp_traces(
            project_id=project_id,
            decoded_traces=decoded_traces,
            org_id=org_uuid,
        )
    finally:
        sem.release()

    ctype_base = content_type.split(";")[0].strip().lower()
    if ctype_base in {"application/x-protobuf", "application/protobuf"}:
        # ExportTraceServiceResponse{} with empty partialSuccess
        return Response(content=b"", media_type="application/x-protobuf", status_code=200)
    return {
        "partialSuccess": {"rejectedSpans": 0},
        "accepted_spans": summary["accepted_spans"],
        "duplicate_spans": summary["duplicate_spans"],
        "traces_affected": summary["traces_affected"],
    }


@router.get("/", response_model=TraceListResponse)
async def list_traces(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None),
    search: str | None = Query(default=None),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
    model: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    sort_by: str = Query(default="start_time", pattern="^(start_time|duration_ms)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
):
    """List traces for an explicitly authorized project."""
    await check_rate_limit(request, response, "management_read")
    trace_service = get_trace_service(db)
    trace_status = parse_trace_status_filter(status)

    result = await trace_service.list_traces(
        uuid.UUID(str(project.id)),
        limit=limit,
        offset=offset,
        status=trace_status,
        search=search,
        start_date=start_date,
        end_date=end_date,
        model=model,
        provider=provider,
        sort_by=sort_by,
        sort_order=sort_order,
    )

    traces = [TraceResponse(**item) for item in result["data"]]
    return TraceListResponse(data=traces, meta=result["meta"])


@router.get("/{trace_id}", response_model=TraceTreeResponse)
async def get_trace(
    trace_id: str,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get a specific trace with span hierarchy for an explicitly authorized project."""
    await check_rate_limit(request, response, "management_read")
    trace_service = get_trace_service(db)
    trace_tree = await trace_service.get_trace_tree(trace_id, uuid.UUID(str(project.id)))
    if not trace_tree:
        raise NotFoundError("Trace not found")
    return trace_tree


@router.post("/{trace_id}/finalize")
async def finalize_trace(
    trace_id: str,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_project_write_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Mark a trace as completed for an explicitly authorized project."""
    await check_rate_limit(request, response, "management_write")
    trace_service = get_trace_service(db)
    trace = await trace_service.finalize_trace(trace_id, uuid.UUID(str(project.id)))
    if not trace:
        raise NotFoundError("Trace not found")
    return {"status": "finalized", "trace_id": trace.trace_id, "duration_ms": trace.duration_ms}


@router.get("/{trace_id}/spans", response_model=list[SpanResponse])
async def list_spans(
    trace_id: str,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get all spans for a trace within an explicitly authorized project."""
    await check_rate_limit(request, response, "management_read")
    trace_service = get_trace_service(db)
    spans = await trace_service.list_spans(trace_id, uuid.UUID(str(project.id)))
    if spans is None:
        raise NotFoundError("Trace not found")
    return [span_to_response(s) for s in spans]
