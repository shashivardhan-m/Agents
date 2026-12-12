"""Dataset management endpoints (project-scoped, versioned, content-hashed)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_user,
    require_path_project_admin_access,
    require_path_project_read_access,
    require_path_project_write_access,
)
from app.core.exceptions import ValidationError
from app.core.rate_limiter import check_rate_limit
from app.middleware import request_id_var
from app.models import Project, User
from app.schemas import (
    CreateDatasetRequest,
    CreateDatasetVersionRequest,
    DatasetItemResponse,
    DatasetListResponse,
    DatasetResponse,
    DatasetVersionDetailResponse,
    DatasetVersionResponse,
    PaginationMeta,
)
from app.services.audit import AuditService
from app.services.datasets import DatasetService

router = APIRouter()

_DATASET_KINDS = frozenset({"evaluation", "regression", "golden", "custom"})


@router.post(
    "/{project_id}/datasets", response_model=DatasetResponse, status_code=status.HTTP_201_CREATED
)
async def create_dataset(
    payload: CreateDatasetRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    if payload.kind not in _DATASET_KINDS:
        raise ValidationError(f"Invalid dataset kind '{payload.kind}'")
    svc = DatasetService(db)
    ds = await svc.create_dataset(
        org_id=str(project.org_id),
        project_id=str(project.id),
        created_by=str(current_user.id),
        name=payload.name,
        description=payload.description,
        kind=payload.kind,
    )
    AuditService(db).add_event(
        action="dataset.created",
        resource_type="dataset",
        resource_id=ds.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": ds.name, "kind": ds.kind},
    )
    await db.commit()
    await db.refresh(ds)
    return DatasetResponse.model_validate(ds)


@router.get("/{project_id}/datasets", response_model=DatasetListResponse)
async def list_datasets(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    await check_rate_limit(request, response, "management_read")
    svc = DatasetService(db)
    all_rows = await svc.list_datasets(str(project.id))
    page = all_rows[offset : offset + limit]
    total = len(all_rows)
    return DatasetListResponse(
        data=[DatasetResponse.model_validate(d) for d in page],
        meta=PaginationMeta(
            total=total,
            page=offset // limit + 1,
            page_size=limit,
            has_next=offset + limit < total,
            has_prev=offset > 0,
        ),
    )


@router.get("/{project_id}/datasets/{dataset_id}", response_model=DatasetResponse)
async def get_dataset(
    dataset_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    ds = await DatasetService(db).get_dataset(str(project.id), str(dataset_id))
    return DatasetResponse.model_validate(ds)


@router.delete("/{project_id}/datasets/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_dataset(
    dataset_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_admin_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    svc = DatasetService(db)
    ds = await svc.get_dataset(str(project.id), str(dataset_id))
    name = ds.name
    await svc.delete_dataset(str(project.id), str(dataset_id))
    AuditService(db).add_event(
        action="dataset.deleted",
        resource_type="dataset",
        resource_id=dataset_id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": name},
    )
    await db.commit()
    return None


@router.post(
    "/{project_id}/datasets/{dataset_id}/versions",
    response_model=DatasetVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_dataset_version(
    dataset_id: uuid.UUID,
    payload: CreateDatasetVersionRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a new immutable dataset version from supplied items."""
    await check_rate_limit(request, response, "management_write")
    svc = DatasetService(db)
    ds = await svc.get_dataset(str(project.id), str(dataset_id))
    items = [i.model_dump(exclude_none=False) for i in payload.items]
    version = await svc.create_version(
        dataset=ds,
        created_by=str(current_user.id),
        items=items,
        status=payload.status,
    )
    AuditService(db).add_event(
        action="dataset.version_created",
        resource_type="dataset_version",
        resource_id=version.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "dataset_id": str(dataset_id),
            "version": version.version,
            "item_count": version.item_count,
            "content_hash": version.content_hash,
        },
    )
    await db.commit()
    await db.refresh(version)
    return DatasetVersionResponse.model_validate(version)


@router.get(
    "/{project_id}/datasets/{dataset_id}/versions", response_model=list[DatasetVersionResponse]
)
async def list_dataset_versions(
    dataset_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    rows = await DatasetService(db).list_versions(str(project.id), str(dataset_id))
    return [DatasetVersionResponse.model_validate(v) for v in rows]


@router.get(
    "/{project_id}/datasets/{dataset_id}/versions/{version_id}",
    response_model=DatasetVersionDetailResponse,
)
async def get_dataset_version(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    await check_rate_limit(request, response, "management_read")
    svc = DatasetService(db)
    await svc.get_dataset(str(project.id), str(dataset_id))
    version = await svc.get_version(str(project.id), str(version_id))
    if str(version.dataset_id) != str(dataset_id):
        from app.core.exceptions import NotFoundError

        raise NotFoundError("Dataset version not found")
    items, _total = await svc.list_items(
        str(project.id), str(version_id), limit=limit, offset=offset
    )
    base = DatasetVersionResponse.model_validate(version)
    return DatasetVersionDetailResponse(
        **base.model_dump(), items=[DatasetItemResponse.model_validate(i) for i in items]
    )


@router.get(
    "/{project_id}/datasets/{dataset_id}/versions/{version_id}/items",
    response_model=list[DatasetItemResponse],
)
async def list_dataset_items(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    await check_rate_limit(request, response, "management_read")
    svc = DatasetService(db)
    await svc.get_dataset(str(project.id), str(dataset_id))
    items, _total = await svc.list_items(
        str(project.id), str(version_id), limit=limit, offset=offset
    )
    return [DatasetItemResponse.model_validate(i) for i in items]
