"""Centralized security and administrative audit logging service."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import and_, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.middleware import redact_sensitive_text, request_id_var
from app.models import AuditLog

_SENSITIVE_AUDIT_KEYS = frozenset(
    {
        "password",
        "hashed_password",
        "access_token",
        "refresh_token",
        "token",
        "secret",
        "secret_key",
        "api_key",
        "full_key",
        "key_hash",
        "authorization",
        "cookie",
        "csrf",
        "prompt",
        "response",
        "completion",
    }
)


def sanitize_audit_metadata(
    data: dict[str, Any] | None, *, max_depth: int = 4
) -> dict[str, Any] | None:
    """Recursively redact secret-looking keys and patterns before persisting audit metadata."""
    if data is None:
        return None

    def _clean(obj: Any, depth: int) -> Any:
        if depth > max_depth:
            return "[truncated]"
        if isinstance(obj, dict):
            out: dict[str, Any] = {}
            for k, v in obj.items():
                key_str = str(k)
                lower_key = key_str.lower()
                if any(s in lower_key for s in _SENSITIVE_AUDIT_KEYS):
                    out[key_str] = "[redacted]"
                else:
                    out[key_str] = _clean(v, depth + 1)
            return out
        if isinstance(obj, list):
            return [_clean(item, depth + 1) for item in obj[:50]]
        if isinstance(obj, str):
            redacted = redact_sensitive_text(obj)
            return redacted[:512]
        if isinstance(obj, (int, float, bool)) or obj is None:
            return obj
        return str(obj)[:256]

    cleaned = _clean(data, 0)
    return cleaned if isinstance(cleaned, dict) else {"value": cleaned}


class AuditService:
    """Service for recording transactionally consistent audit events and tenant-scoped reads."""

    def __init__(self, db: AsyncSession):
        self.db = db

    def add_event(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: uuid.UUID | str | None = None,
        org_id: uuid.UUID | str | None = None,
        project_id: uuid.UUID | str | None = None,
        actor_type: str = "user",
        actor_id: uuid.UUID | str | None = None,
        outcome: str = "success",
        request_id: str | None = None,
        sanitized_metadata: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Stage an AuditLog record inside the caller's active transaction."""
        entry = AuditLog(
            id=str(uuid.uuid4()),
            org_id=str(org_id) if org_id else None,
            project_id=str(project_id) if project_id else None,
            actor_type=actor_type,
            actor_id=str(actor_id) if actor_id else None,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            outcome=outcome,
            request_id=request_id or request_id_var.get(),
            sanitized_metadata=sanitize_audit_metadata(sanitized_metadata),
        )
        self.db.add(entry)
        return entry

    async def record_event(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: uuid.UUID | str | None = None,
        org_id: uuid.UUID | str | None = None,
        project_id: uuid.UUID | str | None = None,
        actor_type: str = "user",
        actor_id: uuid.UUID | str | None = None,
        outcome: str = "success",
        request_id: str | None = None,
        sanitized_metadata: dict[str, Any] | None = None,
        commit: bool = False,
    ) -> AuditLog:
        entry = self.add_event(
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            org_id=org_id,
            project_id=project_id,
            actor_type=actor_type,
            actor_id=actor_id,
            outcome=outcome,
            request_id=request_id,
            sanitized_metadata=sanitized_metadata,
        )
        if commit:
            await self.db.commit()
            await self.db.refresh(entry)
        else:
            await self.db.flush()
        return entry

    async def list_for_organization(
        self,
        *,
        org_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        action: str | None = None,
        outcome: str | None = None,
        actor_id: uuid.UUID | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AuditLog], int]:
        filters = [AuditLog.org_id == str(org_id)]
        if project_id is not None:
            filters.append(AuditLog.project_id == str(project_id))
        if action:
            filters.append(AuditLog.action == action)
        if outcome:
            filters.append(AuditLog.outcome == outcome)
        if actor_id is not None:
            filters.append(AuditLog.actor_id == str(actor_id))
        if start_date is not None:
            filters.append(AuditLog.timestamp >= start_date)
        if end_date is not None:
            filters.append(AuditLog.timestamp <= end_date)

        where_clause = and_(*filters)
        total_res = await self.db.execute(select(func.count(AuditLog.id)).where(where_clause))
        total = int(total_res.scalar_one() or 0)

        rows_res = await self.db.execute(
            select(AuditLog)
            .where(where_clause)
            .order_by(desc(AuditLog.timestamp))
            .limit(limit)
            .offset(offset)
        )
        return list(rows_res.scalars().all()), total
