"""Project endpoints and project-scoped management routes with rate limits & audit logs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.traces import parse_trace_status_filter, span_to_response
from app.core.database import get_db
from app.core.dependencies import (
    READ_ROLES,
    WRITE_ROLES,
    authorize_user_for_org,
    get_current_user,
    require_path_project_read_access,
    require_path_project_write_access,
)
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.rate_limiter import check_rate_limit
from app.middleware import request_id_var
from app.models import Project, User
from app.schemas import (
    ApiKeyCreationResponse,
    ApiKeyResponse,
    CreateApiKeyRequest,
    CreateProjectRequest,
    ProjectResponse,
    SpanResponse,
    TraceListResponse,
    TraceMetricsResponse,
    TraceResponse,
    TraceTreeResponse,
    UpdateProjectRequest,
)
from app.services.analysis import AnalysisService
from app.services.audit import AuditService
from app.services.auth import AuthService
from app.services.project import ProjectService
from app.services.trace import TraceService

router = APIRouter()


def get_project_service(db: Annotated[AsyncSession, Depends(get_db)]) -> ProjectService:
    """Dependency to get ProjectService."""
    return ProjectService(db)


@router.post("/", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    request: CreateProjectRequest,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    org_id: uuid.UUID | None = Query(default=None),
):
    """Create a new project in an explicitly authorized organization."""
    resolved_org_id = org_id or request.org_id
    if resolved_org_id is None:
        raise ValidationError("org_id is required to create a project")
    if org_id is not None and request.org_id is not None and org_id != request.org_id:
        raise ValidationError("Query org_id and body org_id must match")

    await authorize_user_for_org(resolved_org_id, current_user, db, required_roles=WRITE_ROLES)
    await check_rate_limit(http_request, response, "management_write")

    project_service = get_project_service(db)
    project = await project_service.create_project(
        org_id=resolved_org_id,
        name=request.name,
        description=request.description,
        environment=request.environment,
    )
    await AuditService(db).record_event(
        action="project.created",
        resource_type="project",
        resource_id=project.id,
        org_id=resolved_org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": project.name, "environment": project.environment.value},
        commit=True,
    )
    return ProjectResponse(
        id=project.id,
        org_id=project.org_id,
        name=project.name,
        description=project.description,
        environment=project.environment,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


@router.get("/", response_model=dict)
async def list_projects(
    org_id: Annotated[uuid.UUID, Query(..., description="Organization ID")],
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List projects for an explicitly authorized organization."""
    await authorize_user_for_org(org_id, current_user, db, required_roles=READ_ROLES)
    await check_rate_limit(http_request, response, "management_read")
    project_service = get_project_service(db)
    return await project_service.list_projects(org_id)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
):
    """Get project by ID (requires membership in parent organization)."""
    await check_rate_limit(http_request, response, "management_read")
    return ProjectResponse(
        id=project.id,
        org_id=project.org_id,
        name=project.name,
        description=project.description,
        environment=project.environment,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    request: UpdateProjectRequest,
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update project name, description, or environment."""
    await check_rate_limit(http_request, response, "management_write")
    project_service = get_project_service(db)
    updated = await project_service.update_project(
        project_id=uuid.UUID(str(project.id)),
        name=request.name,
        description=request.description,
        environment=request.environment,
    )
    await AuditService(db).record_event(
        action="project.updated",
        resource_type="project",
        resource_id=updated.id,
        org_id=updated.org_id,
        project_id=updated.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": updated.name, "environment": updated.environment.value},
        commit=True,
    )
    return ProjectResponse(
        id=updated.id,
        org_id=updated.org_id,
        name=updated.name,
        description=updated.description,
        environment=updated.environment,
        created_at=updated.created_at,
        updated_at=updated.updated_at,
    )


@router.post(
    "/{project_id}/api-keys",
    response_model=ApiKeyCreationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_api_key(
    request: CreateApiKeyRequest,
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a new API key scoped to the specified project."""
    await check_rate_limit(http_request, response, "api_key_create")
    auth_service = AuthService(db)
    api_key, full_key = await auth_service.create_api_key(
        project_id=uuid.UUID(str(project.id)),
        name=request.name,
    )
    await AuditService(db).record_event(
        action="api_key.created",
        resource_type="api_key",
        resource_id=api_key.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"key_prefix": api_key.key_prefix, "name": api_key.name},
        commit=True,
    )
    return ApiKeyCreationResponse(
        id=api_key.id,
        project_id=api_key.project_id,
        key_prefix=api_key.key_prefix,
        full_key=full_key,
        name=api_key.name,
        created_at=api_key.created_at,
    )


@router.get("/{project_id}/api-keys", response_model=dict)
async def list_project_api_keys(
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List API keys scoped to the specified project."""
    await check_rate_limit(http_request, response, "management_read")
    auth_service = AuthService(db)
    keys = await auth_service.api_key_repo.list_by_project(uuid.UUID(str(project.id)))
    return {
        "data": [
            ApiKeyResponse(
                id=k.id,
                project_id=k.project_id,
                key_prefix=k.key_prefix,
                name=k.name,
                created_at=k.created_at,
                last_used_at=k.last_used_at,
                expires_at=k.expires_at,
                revoked_at=k.revoked_at,
            )
            for k in keys
        ],
        "total": len(keys),
    }


@router.post("/{project_id}/api-keys/{key_id}/rotate", response_model=ApiKeyCreationResponse)
async def rotate_project_api_key(
    key_id: uuid.UUID,
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Rotate an API key belonging to the specified project."""
    await check_rate_limit(http_request, response, "api_key_create")
    auth_service = AuthService(db)
    key = await auth_service.api_key_repo.get_by_id(key_id)
    if not key or str(key.project_id) != str(project.id):
        raise NotFoundError("API key not found")
    if key.revoked_at is not None:
        raise ConflictError("Cannot rotate an already revoked API key")

    await auth_service.api_key_repo.revoke(key_id)
    new_key, full_key = await auth_service.create_api_key(
        project_id=uuid.UUID(str(project.id)),
        name=key.name,
    )
    await AuditService(db).record_event(
        action="api_key.rotated",
        resource_type="api_key",
        resource_id=new_key.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "previous_key_id": str(key_id),
            "previous_prefix": key.key_prefix,
            "new_prefix": new_key.key_prefix,
        },
        commit=True,
    )
    return ApiKeyCreationResponse(
        id=new_key.id,
        project_id=new_key.project_id,
        key_prefix=new_key.key_prefix,
        full_key=full_key,
        name=new_key.name,
        created_at=new_key.created_at,
    )


@router.delete("/{project_id}/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_project_api_key(
    key_id: uuid.UUID,
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Revoke an API key belonging to the specified project."""
    await check_rate_limit(http_request, response, "management_write")
    auth_service = AuthService(db)
    key = await auth_service.api_key_repo.get_by_id(key_id)
    if not key or str(key.project_id) != str(project.id):
        raise NotFoundError("API key not found")
    await auth_service.api_key_repo.revoke(key_id)
    await AuditService(db).record_event(
        action="api_key.revoked",
        resource_type="api_key",
        resource_id=key_id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"key_prefix": key.key_prefix, "name": key.name},
        commit=True,
    )
    return None


@router.get("/{project_id}/traces", response_model=TraceListResponse)
async def list_project_traces(
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None),
    search: str | None = Query(default=None),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
    model: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    provenance: str | None = Query(default=None),
    sort_by: str = Query(default="start_time", pattern="^(start_time|duration_ms)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
):
    """List traces scoped to the specified project with filtering and sorting."""
    await check_rate_limit(http_request, response, "management_read")
    trace_service = TraceService(db)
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
        provenance=provenance,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return TraceListResponse(
        data=[TraceResponse(**item) for item in result["data"]],
        meta=result["meta"],
    )


@router.get("/{project_id}/traces/{trace_id}", response_model=TraceTreeResponse)
async def get_project_trace(
    trace_id: str,
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get a trace tree scoped to the specified project."""
    await check_rate_limit(http_request, response, "management_read")
    trace_service = TraceService(db)
    trace_tree = await trace_service.get_trace_tree(trace_id, uuid.UUID(str(project.id)))
    if not trace_tree:
        raise NotFoundError("Trace not found")
    return trace_tree


@router.get("/{project_id}/traces/{trace_id}/spans", response_model=list[SpanResponse])
async def list_project_trace_spans(
    trace_id: str,
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get spans for a trace scoped to the specified project."""
    await check_rate_limit(http_request, response, "management_read")
    trace_service = TraceService(db)
    spans = await trace_service.list_spans(trace_id, uuid.UUID(str(project.id)))
    if spans is None:
        raise NotFoundError("Trace not found")
    return [span_to_response(s) for s in spans]


@router.post("/{project_id}/traces/{trace_id}/finalize")
async def finalize_project_trace(
    trace_id: str,
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Finalize a trace scoped to the specified project."""
    await check_rate_limit(http_request, response, "management_write")
    trace_service = TraceService(db)
    trace = await trace_service.finalize_trace(trace_id, uuid.UUID(str(project.id)))
    if not trace:
        raise NotFoundError("Trace not found")
    return {"status": "finalized", "trace_id": trace.trace_id, "duration_ms": trace.duration_ms}


@router.get("/{project_id}/analytics", response_model=TraceMetricsResponse)
async def get_project_analytics(
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
    provenance: str | None = Query(default=None),
):
    """Get aggregated analytics metrics scoped to the specified project."""
    await check_rate_limit(http_request, response, "analytics")
    analysis_service = AnalysisService(db)
    return await analysis_service.get_project_metrics(
        uuid.UUID(str(project.id)),
        start_date=start_date,
        end_date=end_date,
        provenance=provenance,
    )


@router.get("/{project_id}/analytics/volume", response_model=dict)
async def get_project_analytics_volume(
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    days: int = Query(default=30, ge=1, le=365),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
    bucket: str | None = Query(default=None, pattern="^(hour|day)$"),
    provenance: str | None = Query(default=None),
):
    """Get trace volume series scoped to the specified project."""
    await check_rate_limit(http_request, response, "analytics")
    analysis_service = AnalysisService(db)
    return await analysis_service.get_trace_volume_over_time(
        uuid.UUID(str(project.id)),
        days=days,
        start_date=start_date,
        end_date=end_date,
        bucket=bucket,
        provenance=provenance,
    )
