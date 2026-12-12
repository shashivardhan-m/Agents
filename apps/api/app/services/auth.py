"""Authentication service for user auth, JWT access tokens, rotating sessions, and API keys."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from jwt.exceptions import InvalidTokenError
from passlib.context import CryptContext
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.models import AccountStatus, ApiKey, User, UserSession
from app.repositories.api_key import ApiKeyRepository
from app.repositories.session import SessionRepository
from app.repositories.user import UserRepository
from app.services.audit import AuditService

pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")


def hash_refresh_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of an opaque refresh token (never store plaintext)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_refresh_token() -> str:
    """Generate a high-entropy opaque refresh token."""
    return secrets.token_urlsafe(48)


class AuthService:
    """Service for authentication, session lifecycle, and API key operations."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.user_repo = UserRepository(db)
        self.api_key_repo = ApiKeyRepository(db)
        self.session_repo = SessionRepository(db)
        self.audit = AuditService(db)

    async def register_user(
        self,
        email: str,
        password: str,
        name: str | None = None,
        *,
        request_id: str | None = None,
    ) -> User:
        """Register a new user with password auth and audit logging."""
        hashed_password = self._hash_password(password)
        user = User(
            id=str(uuid.uuid4()),
            email=email.lower(),
            hashed_password=hashed_password,
            name=name,
        )
        self.db.add(user)
        await self.db.flush()
        self.audit.add_event(
            action="auth.register",
            resource_type="user",
            resource_id=user.id,
            actor_type="user",
            actor_id=user.id,
            outcome="success",
            request_id=request_id,
            sanitized_metadata={"email_domain": user.email.split("@")[-1]},
        )
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def authenticate_user(self, email: str, password: str) -> User | None:
        """Authenticate user with email and password."""
        user = await self.user_repo.get_by_email(email.lower())
        if not user:
            return None
        if not self._verify_password(password, user.hashed_password):
            return None
        return user

    def create_access_token(
        self,
        data: dict,
        expires_delta: timedelta | None = None,
        *,
        session_id: str | None = None,
    ) -> str:
        """Create a short-lived signed JWT access token bound optionally to a session ID."""
        to_encode = data.copy()
        now = datetime.now(UTC)
        expire = now + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
        to_encode.update(
            {
                "exp": expire,
                "iat": now,
                "jti": str(uuid.uuid4()),
                "type": "access",
            }
        )
        if session_id is not None:
            to_encode["sid"] = str(session_id)
        return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)

    def verify_token(self, token: str) -> dict | None:
        """Verify and decode a JWT token."""
        try:
            payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
            return payload
        except InvalidTokenError:
            return None

    async def create_session_tokens(
        self,
        user: User,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
        request_id: str | None = None,
    ) -> tuple[str, str, UserSession]:
        """Create a persisted user session and issue access + refresh tokens."""
        raw_refresh = generate_refresh_token()
        refresh_hash = hash_refresh_token(raw_refresh)
        refresh_expires = datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

        session = await self.session_repo.create(
            user_id=user.id,
            refresh_token_hash=refresh_hash,
            expires_at=refresh_expires,
            ip_address=ip_address,
            user_agent=user_agent,
            flush_only=True,
        )
        self.audit.add_event(
            action="auth.login",
            resource_type="user_session",
            resource_id=session.id,
            actor_type="user",
            actor_id=user.id,
            outcome="success",
            request_id=request_id,
            sanitized_metadata={"session_id": session.id, "ip_address": ip_address},
        )
        await self.db.commit()
        await self.db.refresh(session)

        access_token = self.create_access_token(
            data={"sub": str(user.id)},
            expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
            session_id=session.id,
        )
        return access_token, raw_refresh, session

    async def refresh_session(
        self,
        raw_refresh_token: str,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
        request_id: str | None = None,
    ) -> tuple[str, str, UserSession]:
        """Validate a rotating refresh token with row-lock race safety and reuse detection."""
        if not raw_refresh_token or len(raw_refresh_token) < 16:
            raise UnauthorizedError("Invalid refresh token")

        token_hash = hash_refresh_token(raw_refresh_token)
        session = await self.session_repo.get_by_refresh_hash_for_update(token_hash)
        if not session:
            raise UnauthorizedError("Invalid or expired refresh token")

        if session.revoked_at is not None:
            raise UnauthorizedError("Session has been revoked")

        # Refresh token reuse / replay check (previous token presented after rotation)
        if (
            session.previous_refresh_token_hash == token_hash
            and session.refresh_token_hash != token_hash
        ):
            await self.session_repo.revoke_family(
                session.token_family_id, reason="refresh_token_reuse"
            )
            self.audit.add_event(
                action="session.reuse_detected",
                resource_type="user_session",
                resource_id=session.id,
                actor_type="user",
                actor_id=session.user_id,
                outcome="denied",
                request_id=request_id,
                sanitized_metadata={
                    "session_id": session.id,
                    "token_family_id": session.token_family_id,
                    "ip_address": ip_address,
                },
            )
            await self.db.commit()
            raise UnauthorizedError("Refresh token reuse detected; session revoked")

        now = datetime.now(UTC)
        expires_at = (
            session.expires_at
            if session.expires_at.tzinfo
            else session.expires_at.replace(tzinfo=UTC)
        )
        if expires_at <= now:
            await self.session_repo.revoke_session(session.id, reason="expired")
            await self.db.commit()
            raise UnauthorizedError("Refresh token has expired")

        user = await self.user_repo.get_by_id(uuid.UUID(str(session.user_id)))
        if not user or user.status != AccountStatus.ACTIVE:
            await self.session_repo.revoke_all_for_user(session.user_id, reason="account_inactive")
            await self.db.commit()
            raise ForbiddenError("User account is not active")

        new_raw_refresh = generate_refresh_token()
        new_hash = hash_refresh_token(new_raw_refresh)
        new_expires = now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

        await self.session_repo.rotate(
            session,
            new_refresh_hash=new_hash,
            new_expires_at=new_expires,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        self.audit.add_event(
            action="auth.refresh",
            resource_type="user_session",
            resource_id=session.id,
            actor_type="user",
            actor_id=user.id,
            outcome="success",
            request_id=request_id,
            sanitized_metadata={"session_id": session.id},
        )
        await self.db.commit()
        await self.db.refresh(session)

        access_token = self.create_access_token(
            data={"sub": str(user.id)},
            expires_delta=timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
            session_id=session.id,
        )
        return access_token, new_raw_refresh, session

    async def revoke_session_by_id(
        self,
        *,
        session_id: str,
        actor_user_id: uuid.UUID,
        reason: str = "session_revoked",
        request_id: str | None = None,
    ) -> bool:
        """Revoke a specific session belonging to actor_user_id."""
        session = await self.session_repo.get_by_id(session_id)
        if not session or str(session.user_id) != str(actor_user_id):
            return False

        revoked = await self.session_repo.revoke_session(session.id, reason=reason)
        if revoked:
            self.audit.add_event(
                action="session.revoked",
                resource_type="user_session",
                resource_id=session.id,
                actor_type="user",
                actor_id=actor_user_id,
                outcome="success",
                request_id=request_id,
                sanitized_metadata={"session_id": session.id, "reason": reason},
            )
            await self.db.commit()
        return True

    async def logout_session(
        self,
        *,
        session_id: str | None = None,
        raw_refresh_token: str | None = None,
        actor_user_id: uuid.UUID | None = None,
        request_id: str | None = None,
    ) -> None:
        """Revoke the session referenced by access sid and/or refresh token."""
        target_sid = session_id
        resolved_actor = str(actor_user_id) if actor_user_id else None

        if not target_sid and raw_refresh_token:
            sess = await self.session_repo.get_by_refresh_hash_for_update(
                hash_refresh_token(raw_refresh_token)
            )
            if sess:
                target_sid = sess.id
                resolved_actor = resolved_actor or sess.user_id

        if target_sid:
            await self.session_repo.revoke_session(target_sid, reason="logout")
            self.audit.add_event(
                action="auth.logout",
                resource_type="user_session",
                resource_id=target_sid,
                actor_type="user",
                actor_id=resolved_actor,
                outcome="success",
                request_id=request_id,
                sanitized_metadata={"session_id": target_sid},
            )
            await self.db.commit()

    async def revoke_all_user_sessions(
        self,
        *,
        user_id: uuid.UUID,
        reason: str = "logout_all",
        request_id: str | None = None,
    ) -> int:
        ids = await self.session_repo.revoke_all_for_user(str(user_id), reason=reason)
        self.audit.add_event(
            action="session.revoked_all",
            resource_type="user",
            resource_id=user_id,
            actor_type="user",
            actor_id=user_id,
            outcome="success",
            request_id=request_id,
            sanitized_metadata={"revoked_count": len(ids), "reason": reason},
        )
        await self.db.commit()
        return len(ids)

    async def set_user_account_status(
        self,
        *,
        user_id: uuid.UUID,
        new_status: AccountStatus,
        reason: str = "account_deactivated",
        request_id: str | None = None,
    ) -> User | None:
        """Update user account status and revoke all sessions when non-active."""
        user = await self.user_repo.get_by_id(user_id)
        if not user:
            return None
        user.status = new_status
        revoked_ids: list[str] = []
        if new_status != AccountStatus.ACTIVE:
            revoked_ids = await self.session_repo.revoke_all_for_user(str(user_id), reason=reason)
        self.audit.add_event(
            action="user.status_updated",
            resource_type="user",
            resource_id=user_id,
            actor_type="user",
            actor_id=user_id,
            outcome="success",
            request_id=request_id,
            sanitized_metadata={
                "status": new_status.value,
                "revoked_sessions": len(revoked_ids),
            },
        )
        await self.db.commit()
        await self.db.refresh(user)
        return user

    def hash_password(self, password: str) -> str:
        """Hash a password for storage."""
        return self._hash_password(password)

    def verify_password(self, plain_password: str, hashed_password: str) -> bool:
        """Verify a password against its hash."""
        return self._verify_password(plain_password, hashed_password)

    def _hash_password(self, password: str) -> str:
        return pwd_context.hash(password)

    def _verify_password(self, plain_password: str, hashed_password: str) -> bool:
        return pwd_context.verify(plain_password, hashed_password)

    async def create_api_key(
        self,
        project_id: uuid.UUID,
        name: str,
    ) -> tuple[ApiKey, str]:
        """Generate a new API key for a project."""
        full_key = secrets.token_urlsafe(settings.API_KEY_LENGTH)
        key_hash = hashlib.sha256(full_key.encode()).hexdigest()
        key_prefix = full_key[:8]

        api_key = await self.api_key_repo.create(
            project_id=project_id,
            key_hash=key_hash,
            key_prefix=key_prefix,
            name=name,
        )
        return api_key, full_key

    async def verify_api_key(self, full_key: str) -> ApiKey | None:
        """Verify full API key against matching prefix records and return valid key record."""
        if not full_key or len(full_key) < 8:
            return None
        key_prefix = full_key[:8]
        candidates = await self.api_key_repo.list_by_prefix(key_prefix)
        for key in candidates:
            if await self.verify_api_key_hash(full_key, key.key_hash):
                if self.api_key_repo.is_record_valid(key):
                    return key
                return None
        return None

    async def verify_api_key_hash(self, provided_key: str, stored_hash: str) -> bool:
        """Verify an API key against its stored hash."""
        provided_hash = hashlib.sha256(provided_key.encode()).hexdigest()
        return secrets.compare_digest(provided_hash, stored_hash)
