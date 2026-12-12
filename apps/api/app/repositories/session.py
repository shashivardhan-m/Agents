"""Repository for server-tracked user authentication sessions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import desc, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis_client import get_async_redis
from app.models import UserSession

REVOKED_SID_PREFIX = "arp:revoked_sid:"


class SessionRepository:
    """Data-access operations for `user_sessions` and distributed revocation markers."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(
        self,
        *,
        user_id: uuid.UUID | str,
        refresh_token_hash: str,
        expires_at: datetime,
        ip_address: str | None = None,
        user_agent: str | None = None,
        token_family_id: str | None = None,
        flush_only: bool = False,
    ) -> UserSession:
        session = UserSession(
            id=str(uuid.uuid4()),
            user_id=str(user_id),
            token_family_id=token_family_id or str(uuid.uuid4()),
            refresh_token_hash=refresh_token_hash,
            expires_at=expires_at,
            last_used_at=datetime.now(UTC),
            ip_address=ip_address[:64] if ip_address else None,
            user_agent=user_agent[:255] if user_agent else None,
        )
        self.db.add(session)
        if flush_only:
            await self.db.flush()
        else:
            await self.db.commit()
            await self.db.refresh(session)
        return session

    async def get_by_id(self, session_id: str) -> UserSession | None:
        res = await self.db.execute(select(UserSession).where(UserSession.id == session_id))
        return res.scalar_one_or_none()

    async def get_by_refresh_hash_for_update(self, token_hash: str) -> UserSession | None:
        """Fetch session matching active OR previous refresh token hash with row lock."""
        stmt = (
            select(UserSession)
            .where(
                or_(
                    UserSession.refresh_token_hash == token_hash,
                    UserSession.previous_refresh_token_hash == token_hash,
                )
            )
            .with_for_update()
        )
        res = await self.db.execute(stmt)
        return res.scalar_one_or_none()

    async def rotate(
        self,
        session: UserSession,
        *,
        new_refresh_hash: str,
        new_expires_at: datetime,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> UserSession:
        now = datetime.now(UTC)
        session.previous_refresh_token_hash = session.refresh_token_hash
        session.refresh_token_hash = new_refresh_hash
        session.rotated_at = now
        session.last_used_at = now
        session.expires_at = new_expires_at
        if ip_address:
            session.ip_address = ip_address[:64]
        if user_agent:
            session.user_agent = user_agent[:255]
        await self.db.flush()
        return session

    async def revoke_session(self, session_id: str, reason: str = "logout") -> bool:
        now = datetime.now(UTC)
        res = await self.db.execute(
            update(UserSession)
            .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason=reason[:100])
            .returning(UserSession.id)
        )
        updated = res.scalar_one_or_none() is not None
        await self.mark_revoked_in_redis([session_id])
        return updated

    async def revoke_family(
        self, token_family_id: str, reason: str = "reuse_detected"
    ) -> list[str]:
        now = datetime.now(UTC)
        res = await self.db.execute(
            update(UserSession)
            .where(UserSession.token_family_id == token_family_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason=reason[:100])
            .returning(UserSession.id)
        )
        ids = [str(row[0]) for row in res.fetchall()]
        await self.mark_revoked_in_redis(ids)
        return ids

    async def revoke_all_for_user(self, user_id: str, reason: str = "logout_all") -> list[str]:
        now = datetime.now(UTC)
        res = await self.db.execute(
            update(UserSession)
            .where(UserSession.user_id == str(user_id), UserSession.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason=reason[:100])
            .returning(UserSession.id)
        )
        ids = [str(row[0]) for row in res.fetchall()]
        await self.mark_revoked_in_redis(ids)
        return ids

    async def list_for_user(self, user_id: str, limit: int = 50) -> list[UserSession]:
        res = await self.db.execute(
            select(UserSession)
            .where(UserSession.user_id == str(user_id))
            .order_by(desc(UserSession.created_at))
            .limit(limit)
        )
        return list(res.scalars().all())

    async def mark_revoked_in_redis(self, session_ids: list[str]) -> None:
        if not session_ids:
            return
        ttl = max(60, int(settings.ACCESS_TOKEN_EXPIRE_MINUTES) * 60 + 60)
        try:
            redis = get_async_redis()
            pipe = redis.pipeline()
            for sid in session_ids:
                pipe.set(f"{REVOKED_SID_PREFIX}{sid}", "1", ex=ttl)
            await pipe.execute()
        except Exception:
            # DB remains authoritative; fallback check reads DB directly on Redis failure
            pass

    @staticmethod
    async def is_revoked_in_redis(session_id: str) -> bool:
        try:
            redis = get_async_redis()
            return bool(await redis.exists(f"{REVOKED_SID_PREFIX}{session_id}"))
        except Exception:
            return False
