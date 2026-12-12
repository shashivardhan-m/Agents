"""Tenant-scoped read-only security audit log retrieval endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    ADMIN_ROLES,
    authorize_user_for_org,
    get_current_user,
)
from app.core.rate_limiter import check_rate_limit
from app.models import User
from app.schemas import AuditLogListResponse, AuditLogResponse, PaginationMeta
from app.services.audit import AuditService

router = APIRouter()


@router.get("/organizations/{org_id}/audit-logs", response_model=AuditLogListResponse)
async def list_organization_audit_logs(
    org_id: uuid.UUID,
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    project_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    outcome: str | None = Query(default=None),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """Retrieve immutable security audit events for an authorized organization (OWNER/ADMIN)."""
    await authorize_user_for_org(org_id, current_user, db, required_roles=ADMIN_ROLES)
    await check_rate_limit(request, response, "management_read")

    rows, total = await AuditService(db).list_for_organization(
        org_id=org_id,
        project_id=project_id,
        action=action,
        outcome=outcome,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        offset=offset,
    )
    page = (offset // limit) + 1
    return AuditLogListResponse(
        data=[
            AuditLogResponse(
                id=uuid.UUID(r.id),
                org_id=uuid.UUID(r.org_id) if r.org_id else None,
                project_id=uuid.UUID(r.project_id) if r.project_id else None,
                actor_type=r.actor_type,
                actor_id=uuid.UUID(r.actor_id) if r.actor_id else None,
                action=r.action,
                resource_type=r.resource_type,
                resource_id=uuid.UUID(r.resource_id) if r.resource_id else None,
                outcome=r.outcome,
                request_id=r.request_id,
                timestamp=r.timestamp,
                sanitized_metadata=r.sanitized_metadata,
            )
            for r in rows
        ],
        meta=PaginationMeta(
            total=total,
            page=page,
            page_size=limit,
            has_next=(offset + limit) < total,
            has_prev=offset > 0,
        ),
    )
