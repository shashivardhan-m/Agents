"""API key management endpoints with rate limiting, rotation, and audit logging."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    WRITE_ROLES,
    authorize_user_for_project,
    get_current_user,
    require_project_read_access,
    require_project_write_access,
)
from app.core.exceptions import ConflictError, NotFoundError
from app.core.rate_limiter import check_rate_limit
from app.middleware import request_id_var
from app.models import Project, User
from app.schemas import ApiKeyCreationResponse, ApiKeyResponse, CreateApiKeyRequest
from app.services.audit import AuditService
from app.services.auth import AuthService

router = APIRouter()


def get_auth_service(db: Annotated[AsyncSession, Depends(get_db)]) -> AuthService:
    """Dependency to get AuthService."""
    return AuthService(db)


@router.post("/", response_model=ApiKeyCreationResponse, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    request: CreateApiKeyRequest,
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """Create a new API key for an authorized project."""
    await check_rate_limit(http_request, response, "api_key_create")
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


@router.get("/", response_model=dict)
async def list_api_keys(
    http_request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_project_read_access)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """List API keys for an authorized project."""
    await check_rate_limit(http_request, response, "management_read")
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


@router.post("/{key_id}/rotate", response_model=ApiKeyCreationResponse)
async def rotate_api_key(
    key_id: uuid.UUID,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """Rotate an active API key: revoke the existing key and mint a replacement."""
    key = await auth_service.api_key_repo.get_by_id(key_id)
    if not key:
        raise NotFoundError("API key not found")

    project = await authorize_user_for_project(
        uuid.UUID(str(key.project_id)),
        current_user,
        db,
        required_roles=WRITE_ROLES,
    )
    await check_rate_limit(http_request, response, "api_key_create")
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


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    key_id: uuid.UUID,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """Revoke an API key if the authenticated user is authorized for its project."""
    key = await auth_service.api_key_repo.get_by_id(key_id)
    if not key:
        raise NotFoundError("API key not found")

    project = await authorize_user_for_project(
        uuid.UUID(str(key.project_id)),
        current_user,
        db,
        required_roles=WRITE_ROLES,
    )
    await check_rate_limit(http_request, response, "management_write")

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
