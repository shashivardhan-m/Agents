"""Experiment, experiment-run and regression-comparison endpoints."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_user,
    require_path_project_read_access,
    require_path_project_write_access,
)
from app.core.exceptions import ValidationError
from app.core.rate_limiter import check_rate_limit
from app.evaluation import registry
from app.middleware import request_id_var
from app.models import Project, User
from app.schemas import (
    CreateExperimentRequest,
    CreateExperimentRunRequest,
    ExperimentResponse,
    ExperimentRunResponse,
    RegressionCompareRequest,
    RegressionComparisonResponse,
)
from app.services.audit import AuditService
from app.services.experiments import ExperimentService

router = APIRouter()


@router.post(
    "/{project_id}/experiments",
    response_model=ExperimentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_experiment(
    payload: CreateExperimentRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    svc = ExperimentService(db)
    exp = await svc.create_experiment(
        org_id=str(project.org_id),
        project_id=str(project.id),
        created_by=str(current_user.id),
        name=payload.name,
        description=payload.description,
        experiment_type=payload.experiment_type,
        prompt_version_id=str(payload.prompt_version_id) if payload.prompt_version_id else None,
        dataset_version_id=str(payload.dataset_version_id) if payload.dataset_version_id else None,
        baseline_experiment_run_id=str(payload.baseline_experiment_run_id)
        if payload.baseline_experiment_run_id
        else None,
        config=payload.config,
    )
    AuditService(db).add_event(
        action="experiment.created",
        resource_type="experiment",
        resource_id=exp.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": exp.name, "experiment_type": exp.experiment_type},
    )
    await db.commit()
    await db.refresh(exp)
    return ExperimentResponse.model_validate(exp)


@router.get("/{project_id}/experiments", response_model=list[ExperimentResponse])
async def list_experiments(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    rows = await ExperimentService(db).list_experiments(str(project.id))
    return [ExperimentResponse.model_validate(e) for e in rows]


@router.post(
    "/{project_id}/experiments/regressions/compare",
    response_model=RegressionComparisonResponse,
    status_code=status.HTTP_201_CREATED,
)
async def compare_regression(
    payload: RegressionCompareRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Synchronously compare a baseline eval run against a candidate eval run."""
    await check_rate_limit(request, response, "management_write")
    svc = ExperimentService(db)
    comp = await svc.compare_runs(
        project_id=str(project.id),
        org_id=str(project.org_id),
        created_by=str(current_user.id),
        baseline_eval_run_id=str(payload.baseline_eval_run_id),
        candidate_eval_run_id=str(payload.candidate_eval_run_id),
        baseline_experiment_run_id=str(payload.baseline_experiment_run_id)
        if payload.baseline_experiment_run_id
        else None,
        candidate_experiment_run_id=str(payload.candidate_experiment_run_id)
        if payload.candidate_experiment_run_id
        else None,
        thresholds=payload.thresholds,
    )
    AuditService(db).add_event(
        action="regression.compared",
        resource_type="regression_comparison",
        resource_id=comp.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "verdict": comp.verdict,
            "baseline_eval_run_id": str(payload.baseline_eval_run_id),
            "candidate_eval_run_id": str(payload.candidate_eval_run_id),
        },
    )
    await db.commit()
    await db.refresh(comp)
    return RegressionComparisonResponse.model_validate(comp)


@router.get(
    "/{project_id}/experiments/regressions",
    response_model=list[RegressionComparisonResponse],
)
async def list_regressions(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    rows = await ExperimentService(db).list_regressions(str(project.id))
    return [RegressionComparisonResponse.model_validate(r) for r in rows]


@router.get("/{project_id}/experiments/{experiment_id}", response_model=ExperimentResponse)
async def get_experiment(
    experiment_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    exp = await ExperimentService(db).get_experiment(str(project.id), str(experiment_id))
    return ExperimentResponse.model_validate(exp)


@router.post(
    "/{project_id}/experiments/{experiment_id}/runs",
    response_model=ExperimentRunResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_experiment_run(
    experiment_id: uuid.UUID,
    payload: CreateExperimentRunRequest,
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
    svc = ExperimentService(db)
    exp = await svc.get_experiment(str(project.id), str(experiment_id))
    exp_run, eval_run = await svc.create_experiment_run(
        experiment=exp,
        created_by=str(current_user.id),
        variant_name=payload.variant_name,
        model=payload.model,
        prompt_version_id=str(payload.prompt_version_id) if payload.prompt_version_id else None,
        dataset_version_id=str(payload.dataset_version_id) if payload.dataset_version_id else None,
        evaluator_types=list(payload.evaluator_types),
        config=payload.config,
        baseline_experiment_run_id=str(payload.baseline_experiment_run_id)
        if payload.baseline_experiment_run_id
        else None,
        execution_mode=payload.execution_mode,
    )
    AuditService(db).add_event(
        action="experiment.run_created",
        resource_type="experiment_run",
        resource_id=exp_run.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "experiment_id": str(experiment_id),
            "variant_name": payload.variant_name,
            "eval_run_id": str(eval_run.id),
            "execution_mode": payload.execution_mode,
            "status": exp_run.status,
        },
    )
    await db.commit()
    await db.refresh(exp_run)
    return ExperimentRunResponse.model_validate(exp_run)


@router.get(
    "/{project_id}/experiments/{experiment_id}/runs",
    response_model=list[ExperimentRunResponse],
)
async def list_experiment_runs(
    experiment_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    rows = await ExperimentService(db).list_experiment_runs(str(project.id), str(experiment_id))
    return [ExperimentRunResponse.model_validate(r) for r in rows]


@router.get(
    "/{project_id}/experiments/{experiment_id}/runs/{run_id}",
    response_model=ExperimentRunResponse,
)
async def get_experiment_run(
    experiment_id: uuid.UUID,
    run_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    run = await ExperimentService(db).get_experiment_run(str(project.id), str(run_id))
    if str(run.experiment_id) != str(experiment_id):
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Experiment run not found")
    return ExperimentRunResponse.model_validate(run)


@router.post(
    "/{project_id}/experiments/{experiment_id}/runs/{run_id}/cancel",
    response_model=ExperimentRunResponse,
)
async def cancel_experiment_run(
    experiment_id: uuid.UUID,
    run_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    run = await ExperimentService(db).cancel_experiment_run(
        project_id=str(project.id),
        experiment_id=str(experiment_id),
        run_id=str(run_id),
    )
    AuditService(db).add_event(
        action="experiment.run_cancelled",
        resource_type="experiment_run",
        resource_id=run.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"experiment_id": str(experiment_id), "status": run.status},
    )
    await db.commit()
    await db.refresh(run)
    return ExperimentRunResponse.model_validate(run)
