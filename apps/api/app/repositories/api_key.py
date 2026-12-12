"""API key repository for key management."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models import ApiKey


class ApiKeyRepository:
    """Repository for ApiKey entity."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, key_id: uuid.UUID) -> ApiKey | None:
        """Get API key by UUID."""
        result = await self.db.execute(select(ApiKey).where(ApiKey.id == str(key_id)))
        return result.scalar_one_or_none()

    async def list_by_prefix(self, key_prefix: str) -> list[ApiKey]:
        """List all API keys matching a prefix (with parent project eager-loaded)."""
        result = await self.db.execute(
            select(ApiKey)
            .options(joinedload(ApiKey.project))
            .where(ApiKey.key_prefix == key_prefix)
        )
        return list(result.scalars().all())

    async def list_by_project(
        self, project_id: uuid.UUID, limit: int = 100, offset: int = 0
    ) -> list[ApiKey]:
        """List all API keys for a project."""
        result = await self.db.execute(
            select(ApiKey)
            .where(ApiKey.project_id == str(project_id))
            .order_by(ApiKey.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return result.scalars().all()

    async def create(
        self,
        project_id: uuid.UUID,
        key_hash: str,
        key_prefix: str,
        name: str,
        expires_at: datetime | None = None,
    ) -> ApiKey:
        """Create a new API key."""
        key = ApiKey(
            id=str(uuid.uuid4()),
            project_id=str(project_id),
            key_hash=key_hash,
            key_prefix=key_prefix,
            name=name,
            expires_at=expires_at,
        )
        self.db.add(key)
        await self.db.commit()
        await self.db.refresh(key)
        return key

    async def update_last_used(
        self,
        key_id: uuid.UUID,
        used_at: datetime,
        *,
        min_interval_seconds: int = 60,
    ) -> None:
        """Conditionally update last_used_at to reduce hot-row lock contention."""
        cutoff = used_at - timedelta(seconds=min_interval_seconds)
        result = await self.db.execute(
            update(ApiKey)
            .where(
                ApiKey.id == str(key_id),
                or_(ApiKey.last_used_at.is_(None), ApiKey.last_used_at < cutoff),
            )
            .values(last_used_at=used_at)
        )
        if result.rowcount:
            await self.db.commit()

    async def revoke(self, key_id: uuid.UUID) -> ApiKey:
        """Revoke an API key."""
        await self.db.execute(
            update(ApiKey).where(ApiKey.id == str(key_id)).values(revoked_at=datetime.now(UTC))
        )
        await self.db.commit()
        return await self.get_by_id(key_id)

    @staticmethod
    def is_record_valid(key: ApiKey | None) -> bool:
        """Check whether an already-loaded ApiKey row is active (unrevoked and unexpired)."""
        if not key or key.revoked_at is not None:
            return False
        if key.expires_at is not None:
            expires_at = (
                key.expires_at if key.expires_at.tzinfo else key.expires_at.replace(tzinfo=UTC)
            )
            if expires_at < datetime.now(UTC):
                return False
        return True

    async def is_valid(self, key_id: uuid.UUID) -> bool:
        """Check if an API key is valid (not revoked and not expired)."""
        return self.is_record_valid(await self.get_by_id(key_id))

    async def delete(self, key_id: uuid.UUID) -> None:
        """Delete an API key."""
        await self.db.execute(select(ApiKey).where(ApiKey.id == str(key_id)))
        await self.db.commit()
