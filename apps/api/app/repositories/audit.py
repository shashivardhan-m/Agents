"""Audit log repository."""

import uuid

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


class AuditRepository:
    """Repository for audit log entries."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(
        self,
        org_id: uuid.UUID,
        action: str,
        resource_type: str,
        resource_id: uuid.UUID | None = None,
        actor_id: uuid.UUID | None = None,
        sanitized_metadata: dict | None = None,
    ) -> AuditLog:
        """Create an audit log entry."""
        log = AuditLog(
            id=str(uuid.uuid4()),
            org_id=str(org_id),
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            actor_id=str(actor_id) if actor_id else None,
            sanitized_metadata=sanitized_metadata,
        )
        self.db.add(log)
        await self.db.commit()
        await self.db.refresh(log)
        return log

    async def list_by_org(
        self,
        org_id: uuid.UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AuditLog]:
        """List audit logs for an organization."""
        result = await self.db.execute(
            select(AuditLog)
            .where(AuditLog.org_id == str(org_id))
            .order_by(desc(AuditLog.timestamp))
            .limit(limit)
            .offset(offset)
        )
        return result.scalars().all()
