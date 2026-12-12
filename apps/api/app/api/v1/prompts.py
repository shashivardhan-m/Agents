"""Prompt management endpoints: templates, versions, activation, rendering."""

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
from app.core.rate_limiter import check_rate_limit
from app.middleware import request_id_var
from app.models import Project, User
from app.schemas import (
    AddPromptVersionRequest,
    CreatePromptRequest,
    PromptTemplateResponse,
    PromptVersionResponse,
    RenderPromptRequest,
    RenderPromptResponse,
)
from app.services.audit import AuditService
from app.services.prompts import PromptService, extract_variables, render_prompt

router = APIRouter()


@router.post(
    "/{project_id}/prompts",
    response_model=PromptTemplateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_prompt(
    payload: CreatePromptRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    svc = PromptService(db)
    prompt, version = await svc.create_prompt(
        org_id=str(project.org_id),
        project_id=str(project.id),
        created_by=str(current_user.id),
        name=payload.name,
        description=payload.description,
        template_text=payload.template_text,
        model_params=payload.model_params,
        changelog=payload.changelog,
    )
    AuditService(db).add_event(
        action="prompt.created",
        resource_type="prompt_template",
        resource_id=prompt.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": prompt.name, "version": version.version},
    )
    await db.commit()
    await db.refresh(prompt)
    return PromptTemplateResponse.model_validate(prompt)


@router.get("/{project_id}/prompts", response_model=list[PromptTemplateResponse])
async def list_prompts(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    rows = await PromptService(db).list_prompts(str(project.id))
    return [PromptTemplateResponse.model_validate(p) for p in rows]


@router.get("/{project_id}/prompts/{prompt_id}", response_model=PromptTemplateResponse)
async def get_prompt(
    prompt_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    prompt = await PromptService(db).get_prompt(str(project.id), str(prompt_id))
    return PromptTemplateResponse.model_validate(prompt)


@router.post(
    "/{project_id}/prompts/{prompt_id}/versions",
    response_model=PromptVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_prompt_version(
    prompt_id: uuid.UUID,
    payload: AddPromptVersionRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    svc = PromptService(db)
    version = await svc.add_version(
        project_id=str(project.id),
        prompt_id=str(prompt_id),
        created_by=str(current_user.id),
        template_text=payload.template_text,
        model_params=payload.model_params,
        changelog=payload.changelog,
        activate=payload.activate,
    )
    AuditService(db).add_event(
        action="prompt.version_added",
        resource_type="prompt_version",
        resource_id=version.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "prompt_id": str(prompt_id),
            "version": version.version,
            "activate": payload.activate,
        },
    )
    await db.commit()
    await db.refresh(version)
    return PromptVersionResponse.model_validate(version)


@router.get(
    "/{project_id}/prompts/{prompt_id}/versions",
    response_model=list[PromptVersionResponse],
)
async def list_prompt_versions(
    prompt_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    rows = await PromptService(db).list_versions(str(project.id), str(prompt_id))
    return [PromptVersionResponse.model_validate(v) for v in rows]


@router.post(
    "/{project_id}/prompts/{prompt_id}/versions/{version_id}/activate",
    response_model=PromptVersionResponse,
)
async def activate_prompt_version(
    prompt_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    svc = PromptService(db)
    version = await svc.activate_version(str(project.id), str(prompt_id), str(version_id))
    AuditService(db).add_event(
        action="prompt.activated",
        resource_type="prompt_version",
        resource_id=version.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"prompt_id": str(prompt_id), "version": version.version},
    )
    await db.commit()
    await db.refresh(version)
    return PromptVersionResponse.model_validate(version)


@router.post(
    "/{project_id}/prompts/{prompt_id}/versions/{version_id}/render",
    response_model=RenderPromptResponse,
)
async def render_prompt_version(
    prompt_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: RenderPromptRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    svc = PromptService(db)
    version = await svc.get_version(str(project.id), str(prompt_id), str(version_id))
    rendered = render_prompt(version.template_text, payload.variables)
    return RenderPromptResponse(
        rendered=rendered, variables_used=extract_variables(version.template_text)
    )
