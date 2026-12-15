"""Authentication and server-side session lifecycle endpoints."""

from __future__ import annotations

import secrets
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import (
    extract_client_ip,
    http_bearer,
)
from app.core.dependencies import (
    get_current_user as get_authenticated_user,
)
from app.core.rate_limiter import check_rate_limit
from app.middleware import request_id_var
from app.models import AccountStatus, User
from app.schemas import (
    LogoutRequest,
    RefreshTokenRequest,
    RegistrationRequest,
    TokenResponse,
    UserResponse,
    UserSessionResponse,
)
from app.services.audit import AuditService
from app.services.auth import AuthService

router = APIRouter()


def get_auth_service(db: Annotated[AsyncSession, Depends(get_db)]) -> AuthService:
    """Dependency to get AuthService."""
    return AuthService(db)


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(
    http_request: Request,
    response: Response,
    request: RegistrationRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    x_invite_code: str | None = Header(default=None),
):
    """Register a new user."""
    if not settings.ALLOW_PUBLIC_REGISTRATION:
        expected_code = settings.REGISTRATION_INVITE_CODE or ""
        if (
            not expected_code
            or not x_invite_code
            or not secrets.compare_digest(x_invite_code, expected_code)
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Public registration is disabled in this environment",
            )
    await check_rate_limit(http_request, response, "register")
    existing = await auth_service.user_repo.get_by_email(request.email.lower())
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    try:
        user = await auth_service.register_user(
            email=request.email,
            password=request.password,
            name=request.name,
            request_id=request_id_var.get(),
        )
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        ) from exc
    return UserResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        status=user.status,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    request: Request,
    response: Response,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: Annotated[AsyncSession, Depends(get_db)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """Login with email/password, creating a server-tracked session with rotating refresh token."""
    await check_rate_limit(request, response, "login")
    req_id = request_id_var.get()
    client_ip = extract_client_ip(request)
    user_agent = request.headers.get("user-agent")

    user = await auth_service.authenticate_user(form_data.username, form_data.password)
    if not user:
        await AuditService(db).record_event(
            action="auth.login",
            resource_type="user_session",
            actor_type="user",
            outcome="failure",
            request_id=req_id,
            sanitized_metadata={"ip_address": client_ip, "reason": "invalid_credentials"},
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.status != AccountStatus.ACTIVE:
        await AuditService(db).record_event(
            action="auth.login",
            resource_type="user",
            resource_id=user.id,
            actor_type="user",
            actor_id=user.id,
            outcome="denied",
            request_id=req_id,
            sanitized_metadata={"ip_address": client_ip, "reason": "account_inactive"},
            commit=True,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is not active",
        )

    access_token, refresh_token, session = await auth_service.create_session_tokens(
        user,
        ip_address=client_ip,
        user_agent=user_agent,
        request_id=req_id,
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        refresh_expires_in=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        session_id=uuid.UUID(session.id),
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_session(
    request: Request,
    response: Response,
    payload: RefreshTokenRequest,
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """Rotate refresh token and issue a fresh short-lived access token."""
    await check_rate_limit(request, response, "refresh")
    access_token, new_refresh, session = await auth_service.refresh_session(
        payload.refresh_token,
        ip_address=extract_client_ip(request),
        user_agent=request.headers.get("user-agent"),
        request_id=request_id_var.get(),
    )
    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        refresh_expires_in=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        session_id=uuid.UUID(session.id),
    )


@router.post("/logout")
async def logout(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(http_bearer)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    body: LogoutRequest | None = None,
):
    """Revoke the current server-side session."""
    sid: str | None = None
    actor_uid: uuid.UUID | None = None
    if credentials and credentials.scheme.lower() == "bearer":
        token_payload = auth_service.verify_token(credentials.credentials)
        if token_payload:
            if token_payload.get("sid"):
                sid = str(token_payload["sid"])
            if token_payload.get("sub"):
                try:
                    actor_uid = uuid.UUID(str(token_payload["sub"]))
                except (ValueError, TypeError):
                    actor_uid = None

    await auth_service.logout_session(
        session_id=sid,
        raw_refresh_token=body.refresh_token if body else None,
        actor_user_id=actor_uid,
        request_id=request_id_var.get(),
    )
    return {"message": "Successfully logged out"}


@router.post("/logout-all")
async def logout_all_sessions(
    current_user: Annotated[User, Depends(get_authenticated_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """Revoke all active sessions belonging to the authenticated user."""
    count = await auth_service.revoke_all_user_sessions(
        user_id=uuid.UUID(str(current_user.id)),
        reason="logout_all",
        request_id=request_id_var.get(),
    )
    return {"message": "All sessions revoked", "revoked_count": count}


@router.get("/sessions", response_model=dict)
async def list_sessions(
    request: Request,
    current_user: Annotated[User, Depends(get_authenticated_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """List sessions for the current user without exposing token hashes."""
    current_sid = getattr(request.state, "session_id", None)
    sessions = await auth_service.session_repo.list_for_user(str(current_user.id))
    return {
        "data": [
            UserSessionResponse(
                id=uuid.UUID(s.id),
                ip_address=s.ip_address,
                user_agent=s.user_agent,
                created_at=s.created_at,
                last_used_at=s.last_used_at,
                expires_at=s.expires_at,
                revoked_at=s.revoked_at,
                revoked_reason=s.revoked_reason,
                is_current=(current_sid == s.id),
            )
            for s in sessions
        ],
        "total": len(sessions),
    }


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_authenticated_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """Revoke a specific session belonging to the current user."""
    ok = await auth_service.revoke_session_by_id(
        session_id=str(session_id),
        actor_user_id=uuid.UUID(str(current_user.id)),
        reason="user_revoked",
        request_id=request_id_var.get(),
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )
    return None


@router.post("/deactivate", response_model=UserResponse)
async def deactivate_self(
    current_user: Annotated[User, Depends(get_authenticated_user)],
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
):
    """Deactivate the authenticated user's account and revoke all active sessions."""
    updated = await auth_service.set_user_account_status(
        user_id=uuid.UUID(str(current_user.id)),
        new_status=AccountStatus.SUSPENDED,
        reason="account_deactivated",
        request_id=request_id_var.get(),
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    return UserResponse(
        id=updated.id,
        email=updated.email,
        name=updated.name,
        status=updated.status,
        created_at=updated.created_at,
        updated_at=updated.updated_at,
    )


@router.get("/me", response_model=UserResponse)
async def get_current_user_profile(
    current_user: Annotated[User, Depends(get_authenticated_user)],
):
    """Get current authenticated user."""
    return UserResponse(
        id=current_user.id,
        email=current_user.email,
        name=current_user.name,
        status=current_user.status,
        created_at=current_user.created_at,
        updated_at=current_user.updated_at,
    )
