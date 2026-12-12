"""FastAPI dependency injection for authentication, session validation, and authorization."""

from __future__ import annotations

import ipaddress
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import ForbiddenError, NotFoundError
from app.models import (
    AccountStatus,
    MembershipStatus,
    OrganizationMembership,
    Project,
    Role,
    User,
)
from app.repositories.organization import OrganizationRepository
from app.repositories.project import ProjectRepository
from app.repositories.session import SessionRepository
from app.services.audit import AuditService
from app.services.auth import AuthService

http_bearer = HTTPBearer(auto_error=False)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

READ_ROLES = frozenset({Role.OWNER, Role.ADMIN, Role.DEVELOPER, Role.VIEWER})
WRITE_ROLES = frozenset({Role.OWNER, Role.ADMIN, Role.DEVELOPER})
ADMIN_ROLES = frozenset({Role.OWNER, Role.ADMIN})


def extract_client_ip(request: Request) -> str:
    """Resolve client IP without trusting X-Forwarded-For unless peer is in TRUSTED_PROXY_IPS."""
    peer_ip = request.client.host if request.client else "unknown"
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for and settings.TRUSTED_PROXY_IPS:
        try:
            peer_addr = ipaddress.ip_address(peer_ip)
            trusted_nets = settings.trusted_proxy_networks()
            if any(peer_addr in net for net in trusted_nets):
                first_hop = forwarded_for.split(",")[0].strip()
                if first_hop:
                    ipaddress.ip_address(first_hop)
                    return first_hop
        except ValueError:
            pass
    return peer_ip


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(http_bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Validate JWT access token, active server session, and active user status."""
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer authentication credentials required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    auth_service = AuthService(db)
    payload = auth_service.verify_token(credentials.credentials)
    if not payload or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token_type = payload.get("type", "access")
    if token_type != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_id = uuid.UUID(str(payload.get("sub")))
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token subject",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    sid = payload.get("sid")
    if sid:
        sid_str = str(sid)
        if await SessionRepository.is_revoked_in_redis(sid_str):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )
        session = await auth_service.session_repo.get_by_id(sid_str)
        if not session or str(session.user_id) != str(user_id):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session not found",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if session.revoked_at is not None:
            await auth_service.session_repo.mark_revoked_in_redis([sid_str])
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )
        expires_at = (
            session.expires_at
            if session.expires_at.tzinfo
            else session.expires_at.replace(tzinfo=UTC)
        )
        if expires_at <= datetime.now(UTC):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session has expired",
                headers={"WWW-Authenticate": "Bearer"},
            )
        request.state.session_id = sid_str

    user = await auth_service.user_repo.get_by_id(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.status != AccountStatus.ACTIVE:
        await auth_service.session_repo.revoke_all_for_user(str(user.id), reason="account_inactive")
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is not active",
        )

    request.state.user_id = str(user.id)
    return user


async def require_api_key_project(
    request: Request,
    api_key: str | None = Depends(api_key_header),
    db: AsyncSession = Depends(get_db),
) -> uuid.UUID:
    """Authenticate an ingestion request strictly via X-API-Key and return its project UUID."""
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="API key required",
        )

    auth_service = AuthService(db)
    key_record = await auth_service.verify_api_key(api_key)
    if not key_record:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired, or revoked API key",
        )

    now = datetime.now(UTC)
    last_used = key_record.last_used_at
    if last_used is not None and last_used.tzinfo is None:
        last_used = last_used.replace(tzinfo=UTC)
    if last_used is None or last_used < (now - timedelta(seconds=60)):
        await auth_service.api_key_repo.update_last_used(
            uuid.UUID(str(key_record.id)),
            now,
        )
    request.state.api_key_id = str(key_record.id)
    request.state.api_key_prefix = str(key_record.key_prefix)
    request.state.project_id = str(key_record.project_id)
    if getattr(key_record, "project", None) is not None:
        request.state.org_id = str(key_record.project.org_id)
    return uuid.UUID(str(key_record.project_id))


async def authorize_user_for_org(
    org_id: uuid.UUID,
    current_user: User,
    db: AsyncSession,
    *,
    required_roles: frozenset[Role] = READ_ROLES,
) -> OrganizationMembership:
    """Verify organization exists and current_user holds an active authorized membership."""
    org_repo = OrganizationRepository(db)
    org = await org_repo.get_by_id(org_id)
    if not org:
        raise NotFoundError("Organization not found")

    membership = await org_repo.get_user_org_membership(
        uuid.UUID(str(current_user.id)),
        org_id,
    )
    if not membership or membership.status != MembershipStatus.ACTIVE:
        await AuditService(db).record_event(
            action="authorization.denied",
            resource_type="organization",
            resource_id=org_id,
            org_id=org_id,
            actor_type="user",
            actor_id=current_user.id,
            outcome="denied",
            sanitized_metadata={"reason": "not_active_member"},
            commit=True,
        )
        raise ForbiddenError("Access denied to this organization")

    if membership.role not in required_roles:
        await AuditService(db).record_event(
            action="authorization.denied",
            resource_type="organization",
            resource_id=org_id,
            org_id=org_id,
            actor_type="user",
            actor_id=current_user.id,
            outcome="denied",
            sanitized_metadata={"reason": "insufficient_role", "role": membership.role.value},
            commit=True,
        )
        raise ForbiddenError("Insufficient permissions in this organization")

    return membership


async def authorize_user_for_project(
    project_id: uuid.UUID,
    current_user: User,
    db: AsyncSession,
    *,
    required_roles: frozenset[Role] = READ_ROLES,
) -> Project:
    """Verify project exists and current_user is authorized via its parent organization."""
    project_repo = ProjectRepository(db)
    project = await project_repo.get_by_id(project_id)
    if not project:
        raise NotFoundError("Project not found")

    org_repo = OrganizationRepository(db)
    membership = await org_repo.get_user_org_membership(
        uuid.UUID(str(current_user.id)),
        uuid.UUID(str(project.org_id)),
    )
    if not membership or membership.status != MembershipStatus.ACTIVE:
        await AuditService(db).record_event(
            action="authorization.denied",
            resource_type="project",
            resource_id=project_id,
            org_id=project.org_id,
            project_id=project_id,
            actor_type="user",
            actor_id=current_user.id,
            outcome="denied",
            sanitized_metadata={"reason": "not_active_member"},
            commit=True,
        )
        raise ForbiddenError("Access denied to this project")

    if membership.role not in required_roles:
        await AuditService(db).record_event(
            action="authorization.denied",
            resource_type="project",
            resource_id=project_id,
            org_id=project.org_id,
            project_id=project_id,
            actor_type="user",
            actor_id=current_user.id,
            outcome="denied",
            sanitized_metadata={"reason": "insufficient_role", "role": membership.role.value},
            commit=True,
        )
        raise ForbiddenError("Insufficient permissions for this project")

    return project


async def require_project_read_access(
    project_id: uuid.UUID = Query(..., description="Authorized project ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Project:
    """Require authenticated user with read access to the explicitly specified project_id."""
    return await authorize_user_for_project(
        project_id,
        current_user,
        db,
        required_roles=READ_ROLES,
    )


async def require_project_write_access(
    project_id: uuid.UUID = Query(..., description="Authorized project ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Project:
    """Require authenticated user with write access to the explicitly specified project_id."""
    return await authorize_user_for_project(
        project_id,
        current_user,
        db,
        required_roles=WRITE_ROLES,
    )


async def require_path_project_read_access(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Project:
    """Require authenticated user with read access to path parameter project_id."""
    return await authorize_user_for_project(
        project_id,
        current_user,
        db,
        required_roles=READ_ROLES,
    )


async def require_path_project_write_access(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Project:
    """Require authenticated user with write access to path parameter project_id."""
    return await authorize_user_for_project(
        project_id,
        current_user,
        db,
        required_roles=WRITE_ROLES,
    )


async def require_path_project_admin_access(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Project:
    """Require authenticated user with admin/owner access to path parameter project_id."""
    return await authorize_user_for_project(
        project_id,
        current_user,
        db,
        required_roles=ADMIN_ROLES,
    )
