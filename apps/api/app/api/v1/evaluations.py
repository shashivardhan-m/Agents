"""Evaluation engine endpoints: catalog, stateless preview, runs, results, claims."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_user,
    require_path_project_read_access,
    require_path_project_write_access,
)
from app.core.exceptions import NotFoundError, ValidationError
from app.core.rate_limiter import check_rate_limit
from app.evaluation import aggregate_outcomes, registry
from app.middleware import request_id_var
from app.models import ClaimAssessment, EvalResult, EvalRun, Project, User
from app.schemas import (
    ClaimAssessmentResponse,
    CreateEvalRunRequest,
    EvalPreviewRequest,
    EvalPreviewResponse,
    EvalResultPreview,
    EvalResultResponse,
    EvalRunDetailResponse,
    EvalRunListResponse,
    EvalRunResponse,
    EvaluatorCatalogItem,
    PaginationMeta,
)
from app.services.audit import AuditService
from app.services.evaluation import EvaluationService, input_from_payload

router = APIRouter()


def _claim_response(c: ClaimAssessment) -> ClaimAssessmentResponse:
    return ClaimAssessmentResponse(
        claim_text=c.claim_text,
        claim_index=c.claim_index,
        support_status=c.support_status,
        support_score=c.support_score,
        nli_label=c.nli_label,
        nli_scores=c.nli_scores,
        evidence_texts=list(c.evidence_texts or []),
        rationale=c.rationale,
    )


def _run_response(run: EvalRun) -> EvalRunResponse:
    return EvalRunResponse(
        id=uuid.UUID(str(run.id)),
        org_id=uuid.UUID(str(run.org_id)),
        project_id=uuid.UUID(str(run.project_id)),
        name=run.name,
        dataset_version_id=uuid.UUID(str(run.dataset_version_id))
        if run.dataset_version_id
        else None,
        trace_id=run.trace_id,
        experiment_id=uuid.UUID(str(run.experiment_id)) if run.experiment_id else None,
        evaluator_types=list(run.evaluator_types or []),
        config=run.config,
        status=run.status,
        job_id=run.job_id,
        aggregate_metrics=run.aggregate_metrics,
        summary=run.summary,
        error_code=run.error_code,
        sanitized_error=run.sanitized_error,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        created_by=run.created_by,
    )


def _result_response(r: EvalResult) -> EvalResultResponse:
    return EvalResultResponse(
        id=uuid.UUID(str(r.id)),
        eval_run_id=uuid.UUID(str(r.eval_run_id)),
        project_id=uuid.UUID(str(r.project_id)),
        dataset_item_id=r.dataset_item_id,
        trace_id=r.trace_id,
        span_id=r.span_id,
        evaluator_type=r.evaluator_type,
        score=r.score,
        passed=r.passed,
        verdict=r.verdict,
        rationale=r.rationale,
        evidence=r.evidence,
        metrics=r.metrics,
        created_at=r.created_at,
    )


@router.get("/{project_id}/evaluations/evaluators", response_model=list[EvaluatorCatalogItem])
async def list_evaluators(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
):
    await check_rate_limit(request, response, "management_read")
    return [EvaluatorCatalogItem(**item) for item in registry.catalog()]


@router.post("/{project_id}/evaluations/preview", response_model=EvalPreviewResponse)
async def preview_evaluation(
    payload: EvalPreviewRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Stateless evaluator preview over a supplied input (no run persisted)."""
    await check_rate_limit(request, response, "management_read")
    try:
        for name in payload.evaluator_types:
            registry.get(name)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    inp = input_from_payload(payload.model_dump())
    # trace-derived preview: fill missing fields from the stored trace/span
    if payload.trace_id and (inp.output_text is None or inp.context_text is None):
        svc = EvaluationService(db)
        trace_inputs = await svc._trace_input(str(project.id), payload.trace_id)  # noqa: SLF001
        if trace_inputs:
            base = trace_inputs[0]
            inp.output_text = inp.output_text or base.output_text
            inp.input_text = inp.input_text or base.input_text
            inp.context_text = inp.context_text or base.context_text
            inp.contexts = inp.contexts or base.contexts
            inp.expected_output = inp.expected_output or base.expected_output
            inp.metadata = {**base.metadata, **inp.metadata}
    try:
        outcomes = registry.run_many(payload.evaluator_types, inp, payload.config)
    except (ValueError, RuntimeError, NotImplementedError, TimeoutError) as exc:
        raise ValidationError(str(exc)) from exc
    # dedupe claims across evaluators that share grounding (keep first per claim text+type order)
    seen_claims: set[tuple[str, int]] = set()
    previews: list[EvalResultPreview] = []
    for o in outcomes:
        claims = []
        for c in o.claims:
            key = (c.claim_text, c.claim_index)
            if key in seen_claims and o.evaluator_type != "grounding":
                continue
            seen_claims.add(key)
            claims.append(
                ClaimAssessmentResponse(
                    claim_text=c.claim_text,
                    claim_index=c.claim_index,
                    support_status=c.support_status,
                    support_score=c.support_score,
                    nli_label=c.nli_label,
                    nli_scores=c.nli_scores,
                    evidence_texts=c.evidence_texts,
                    rationale=c.rationale,
                )
            )
        previews.append(
            EvalResultPreview(
                evaluator_type=o.evaluator_type,
                score=o.score,
                passed=o.passed,
                verdict=o.verdict,
                rationale=o.rationale,
                evidence=o.evidence,
                metrics=o.metrics,
                claims=claims,
            )
        )
    return EvalPreviewResponse(results=previews, aggregate=aggregate_outcomes(outcomes))


@router.post(
    "/{project_id}/evaluations/runs",
    response_model=EvalRunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_eval_run(
    payload: CreateEvalRunRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    try:
        for name in payload.evaluator_types:
            registry.get(name)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    if not payload.dataset_version_id and not payload.trace_id:
        raise ValidationError(
            "Either dataset_version_id or trace_id is required to create an evaluation run"
        )
    svc = EvaluationService(db)
    try:
        run = await svc.create_eval_run(
            org_id=str(project.org_id),
            project_id=str(project.id),
            created_by=str(current_user.id),
            name=payload.name,
            dataset_version_id=str(payload.dataset_version_id)
            if payload.dataset_version_id
            else None,
            trace_id=payload.trace_id,
            evaluator_types=list(payload.evaluator_types),
            config=payload.config,
            execution_mode=payload.execution_mode,
        )
    except (ValueError, RuntimeError, NotImplementedError, TimeoutError) as exc:
        raise ValidationError(str(exc)) from exc
    AuditService(db).add_event(
        action="evaluation.run_created",
        resource_type="eval_run",
        resource_id=run.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "evaluator_types": list(payload.evaluator_types),
            "execution_mode": payload.execution_mode,
            "dataset_version_id": str(payload.dataset_version_id)
            if payload.dataset_version_id
            else None,
            "trace_id": payload.trace_id,
            "status": run.status,
        },
    )
    await db.commit()
    await db.refresh(run)
    return _run_response(run)


@router.get("/{project_id}/evaluations/runs", response_model=EvalRunListResponse)
async def list_eval_runs(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    await check_rate_limit(request, response, "management_read")
    filters = [EvalRun.project_id == str(project.id)]
    if status_filter:
        filters.append(EvalRun.status == status_filter)
    total = int(
        (await db.execute(select(func.count(EvalRun.id)).where(*filters))).scalar_one() or 0
    )
    rows = list(
        (
            await db.execute(
                select(EvalRun)
                .where(*filters)
                .order_by(EvalRun.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return EvalRunListResponse(
        data=[_run_response(r) for r in rows],
        meta=PaginationMeta(
            total=total,
            page=offset // limit + 1,
            page_size=limit,
            has_next=offset + limit < total,
            has_prev=offset > 0,
        ),
    )


async def _get_run(db: AsyncSession, project_id: str, run_id: str) -> EvalRun:
    run = (
        await db.execute(
            select(EvalRun).where(EvalRun.id == run_id, EvalRun.project_id == str(project_id))
        )
    ).scalar_one_or_none()
    if run is None:
        raise NotFoundError("Evaluation run not found")
    return run


@router.get("/{project_id}/evaluations/runs/{run_id}", response_model=EvalRunDetailResponse)
async def get_eval_run(
    run_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    run = await _get_run(db, str(project.id), str(run_id))
    results = list(
        (
            await db.execute(
                select(EvalResult)
                .where(EvalResult.eval_run_id == str(run.id))
                .order_by(EvalResult.created_at)
            )
        )
        .scalars()
        .all()
    )
    claims = list(
        (
            await db.execute(
                select(ClaimAssessment)
                .where(ClaimAssessment.eval_run_id == str(run.id))
                .order_by(ClaimAssessment.claim_index, ClaimAssessment.created_at)
            )
        )
        .scalars()
        .all()
    )
    base = _run_response(run)
    return EvalRunDetailResponse(
        **base.model_dump(),
        results=[_result_response(r) for r in results],
        claims=[_claim_response(c) for c in claims],
    )


@router.get(
    "/{project_id}/evaluations/runs/{run_id}/results", response_model=list[EvalResultResponse]
)
async def list_eval_run_results(
    run_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    evaluator_type: str | None = Query(default=None),
):
    await check_rate_limit(request, response, "management_read")
    run = await _get_run(db, str(project.id), str(run_id))
    filters = [EvalResult.eval_run_id == str(run.id)]
    if evaluator_type:
        filters.append(EvalResult.evaluator_type == evaluator_type)
    rows = list(
        (await db.execute(select(EvalResult).where(*filters).order_by(EvalResult.created_at)))
        .scalars()
        .all()
    )
    return [_result_response(r) for r in rows]
