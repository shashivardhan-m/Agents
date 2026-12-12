"""Organization and membership endpoints with RBAC, rate limiting, and audit logging."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.dependencies import (
    ADMIN_ROLES,
    READ_ROLES,
    WRITE_ROLES,
    authorize_user_for_org,
    get_current_user,
)
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.rate_limiter import check_rate_limit
from app.middleware import request_id_var
from app.models import MembershipStatus, OrganizationMembership, Role, User
from app.repositories.user import UserRepository
from app.schemas import (
    AddMemberRequest,
    CreateOrganizationRequest,
    CreateProjectRequest,
    OrganizationMemberDetailResponse,
    OrganizationResponse,
    ProjectResponse,
    UpdateMemberRoleRequest,
    UpdateOrganizationRequest,
)
from app.services.audit import AuditService
from app.services.organization import OrganizationService
from app.services.project import ProjectService

router = APIRouter()


def get_org_service(db: Annotated[AsyncSession, Depends(get_db)]) -> OrganizationService:
    """Dependency to get OrganizationService."""
    return OrganizationService(db)


@router.post("/", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
async def create_organization(
    request: CreateOrganizationRequest,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a new organization owned by the authenticated user."""
    await check_rate_limit(http_request, response, "management_write")
    org_service = get_org_service(db)
    org = await org_service.create_organization(
        name=request.name,
        slug=request.slug,
        owner_id=uuid.UUID(str(current_user.id)),
    )
    await AuditService(db).record_event(
        action="organization.created",
        resource_type="organization",
        resource_id=org.id,
        org_id=org.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"slug": org.slug, "name": org.name},
        commit=True,
    )
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        created_at=org.created_at,
    )


@router.get("/", response_model=dict)
async def list_organizations(
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List organizations for the authenticated user."""
    await check_rate_limit(http_request, response, "management_read")
    org_service = get_org_service(db)
    return await org_service.get_user_organizations(uuid.UUID(str(current_user.id)))


@router.get("/{org_id}", response_model=OrganizationResponse)
async def get_organization(
    org_id: uuid.UUID,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get organization by ID (requires active membership)."""
    await check_rate_limit(http_request, response, "management_read")
    await authorize_user_for_org(org_id, current_user, db, required_roles=READ_ROLES)
    org_service = get_org_service(db)
    org = await org_service.get_organization(org_id)
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        created_at=org.created_at,
    )


@router.patch("/{org_id}", response_model=OrganizationResponse)
async def update_organization(
    org_id: uuid.UUID,
    request: UpdateOrganizationRequest,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update organization details (requires OWNER or ADMIN role)."""
    await authorize_user_for_org(org_id, current_user, db, required_roles=ADMIN_ROLES)
    await check_rate_limit(http_request, response, "management_write")
    org_service = get_org_service(db)
    org = await org_service.update_organization(
        org_id=org_id,
        name=request.name,
        slug=request.slug,
    )
    await AuditService(db).record_event(
        action="organization.updated",
        resource_type="organization",
        resource_id=org.id,
        org_id=org.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": org.name, "slug": org.slug},
        commit=True,
    )
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        created_at=org.created_at,
    )


@router.get("/{org_id}/members", response_model=dict)
async def list_org_members(
    org_id: uuid.UUID,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List active members of an organization."""
    await authorize_user_for_org(org_id, current_user, db, required_roles=READ_ROLES)
    await check_rate_limit(http_request, response, "management_read")
    res = await db.execute(
        select(OrganizationMembership)
        .where(OrganizationMembership.org_id == str(org_id))
        .options(selectinload(OrganizationMembership.user))
    )
    members = list(res.scalars().all())
    return {
        "data": [
            OrganizationMemberDetailResponse(
                user_id=uuid.UUID(str(m.user_id)),
                org_id=uuid.UUID(str(m.org_id)),
                email=m.user.email,
                name=m.user.name,
                role=m.role,
                status=m.status,
                created_at=m.created_at,
            )
            for m in members
        ],
        "total": len(members),
    }


@router.post(
    "/{org_id}/members",
    response_model=OrganizationMemberDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_org_member(
    org_id: uuid.UUID,
    request: AddMemberRequest,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Add an existing user to an organization (prevents non-OWNER privilege escalation)."""
    actor_membership = await authorize_user_for_org(
        org_id, current_user, db, required_roles=ADMIN_ROLES
    )
    await check_rate_limit(http_request, response, "management_write")

    if request.role == Role.OWNER and actor_membership.role != Role.OWNER:
        await AuditService(db).record_event(
            action="authorization.denied",
            resource_type="organization_membership",
            org_id=org_id,
            actor_type="user",
            actor_id=current_user.id,
            outcome="denied",
            request_id=request_id_var.get(),
            sanitized_metadata={"reason": "only_owner_can_grant_owner"},
            commit=True,
        )
        raise ForbiddenError("Only an organization owner can assign owner role")

    target_user = await UserRepository(db).get_by_email(request.email.lower())
    if not target_user:
        raise NotFoundError("Target user not found")

    existing = await org_id_membership(db, org_id, uuid.UUID(str(target_user.id)))
    if existing is not None:
        raise ConflictError("User is already a member of this organization")

    membership = OrganizationMembership(
        user_id=str(target_user.id),
        org_id=str(org_id),
        role=request.role,
        status=MembershipStatus.ACTIVE,
    )
    db.add(membership)
    AuditService(db).add_event(
        action="membership.created",
        resource_type="organization_membership",
        resource_id=target_user.id,
        org_id=org_id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"role": request.role.value, "target_user_id": str(target_user.id)},
    )
    await db.commit()
    await db.refresh(membership)
    return OrganizationMemberDetailResponse(
        user_id=uuid.UUID(str(target_user.id)),
        org_id=org_id,
        email=target_user.email,
        name=target_user.name,
        role=membership.role,
        status=membership.status,
        created_at=membership.created_at,
    )


async def org_id_membership(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID):
    res = await db.execute(
        select(OrganizationMembership).where(
            OrganizationMembership.org_id == str(org_id),
            OrganizationMembership.user_id == str(user_id),
        )
    )
    return res.scalar_one_or_none()


@router.patch("/{org_id}/members/{member_user_id}", response_model=OrganizationMemberDetailResponse)
async def update_org_member_role(
    org_id: uuid.UUID,
    member_user_id: uuid.UUID,
    request: UpdateMemberRoleRequest,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Change a member's role with privilege escalation protection and audit logging."""
    actor_membership = await authorize_user_for_org(
        org_id, current_user, db, required_roles=ADMIN_ROLES
    )
    await check_rate_limit(http_request, response, "management_write")

    res = await db.execute(
        select(OrganizationMembership)
        .where(
            OrganizationMembership.org_id == str(org_id),
            OrganizationMembership.user_id == str(member_user_id),
        )
        .options(selectinload(OrganizationMembership.user))
    )
    membership = res.scalar_one_or_none()
    if not membership:
        raise NotFoundError("Membership not found")

    if (
        request.role == Role.OWNER or membership.role == Role.OWNER
    ) and actor_membership.role != Role.OWNER:
        await AuditService(db).record_event(
            action="authorization.denied",
            resource_type="organization_membership",
            resource_id=member_user_id,
            org_id=org_id,
            actor_type="user",
            actor_id=current_user.id,
            outcome="denied",
            request_id=request_id_var.get(),
            sanitized_metadata={"reason": "only_owner_can_modify_owner_role"},
            commit=True,
        )
        raise ForbiddenError("Only an organization owner can assign or change owner role")

    previous_role = membership.role
    membership.role = request.role
    AuditService(db).add_event(
        action="membership.role_updated",
        resource_type="organization_membership",
        resource_id=member_user_id,
        org_id=org_id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "target_user_id": str(member_user_id),
            "previous_role": previous_role.value,
            "new_role": request.role.value,
        },
    )
    await db.commit()
    await db.refresh(membership)
    return OrganizationMemberDetailResponse(
        user_id=uuid.UUID(str(membership.user_id)),
        org_id=uuid.UUID(str(membership.org_id)),
        email=membership.user.email,
        name=membership.user.name,
        role=membership.role,
        status=membership.status,
        created_at=membership.created_at,
    )


@router.delete("/{org_id}/members/{member_user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_org_member(
    org_id: uuid.UUID,
    member_user_id: uuid.UUID,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove a member from an organization with audit logging."""
    actor_membership = await authorize_user_for_org(
        org_id, current_user, db, required_roles=ADMIN_ROLES
    )
    await check_rate_limit(http_request, response, "management_write")

    membership = await org_id_membership(db, org_id, member_user_id)
    if not membership:
        raise NotFoundError("Membership not found")
    if membership.role == Role.OWNER and actor_membership.role != Role.OWNER:
        raise ForbiddenError("Only an organization owner can remove an owner")
    if str(member_user_id) == str(current_user.id) and membership.role == Role.OWNER:
        raise ConflictError("Organization owner cannot remove themselves")

    await db.delete(membership)
    AuditService(db).add_event(
        action="membership.removed",
        resource_type="organization_membership",
        resource_id=member_user_id,
        org_id=org_id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"removed_user_id": str(member_user_id)},
    )
    await db.commit()
    return None


@router.post(
    "/{org_id}/projects",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_org_project(
    org_id: uuid.UUID,
    request: CreateProjectRequest,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create a new project scoped to an organization."""
    await authorize_user_for_org(org_id, current_user, db, required_roles=WRITE_ROLES)
    await check_rate_limit(http_request, response, "management_write")
    project_service = ProjectService(db)
    project = await project_service.create_project(
        org_id=org_id,
        name=request.name,
        description=request.description,
        environment=request.environment,
    )
    await AuditService(db).record_event(
        action="project.created",
        resource_type="project",
        resource_id=project.id,
        org_id=org_id,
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


@router.get("/{org_id}/projects", response_model=dict)
async def list_org_projects(
    org_id: uuid.UUID,
    http_request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List projects scoped to an organization."""
    await authorize_user_for_org(org_id, current_user, db, required_roles=READ_ROLES)
    await check_rate_limit(http_request, response, "management_read")
    project_service = ProjectService(db)
    return await project_service.list_projects(org_id)
