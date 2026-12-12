"""Guardrail service: rule CRUD + scan-and-record (hash only, never raw secrets)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.guardrails.engine import GuardrailEngine
from app.models import GuardrailDecision, GuardrailRule

GUARDRAIL_KINDS = frozenset(
    {"prompt_injection", "jailbreak", "pii", "secret", "toxicity", "blocklist", "length_limit"}
)
GUARDRAIL_ACTIONS = frozenset({"allow", "warn", "block", "redact"})


class GuardrailService:
    def __init__(self, db: AsyncSession, engine: GuardrailEngine | None = None):
        self.db = db
        self.engine = engine or GuardrailEngine()

    async def create_rule(
        self,
        *,
        org_id: str,
        project_id: str,
        created_by: str | None,
        name: str,
        kind: str,
        action: str,
        severity: str,
        config: dict[str, Any] | None,
        enabled: bool = True,
    ) -> GuardrailRule:
        rule = GuardrailRule(
            id=str(uuid.uuid4()),
            org_id=str(org_id),
            project_id=str(project_id),
            name=name,
            kind=kind,
            action=action,
            severity=severity,
            config=config or {},
            enabled=enabled,
            created_by=str(created_by) if created_by else None,
        )
        self.db.add(rule)
        await self.db.flush()
        return rule

    async def get_rule(self, project_id: str, rule_id: str) -> GuardrailRule:
        rule = (
            await self.db.execute(
                select(GuardrailRule).where(
                    GuardrailRule.id == rule_id, GuardrailRule.project_id == str(project_id)
                )
            )
        ).scalar_one_or_none()
        if rule is None:
            raise NotFoundError("Guardrail rule not found")
        return rule

    async def list_rules(self, project_id: str) -> list[GuardrailRule]:
        rows = (
            (
                await self.db.execute(
                    select(GuardrailRule)
                    .where(GuardrailRule.project_id == str(project_id))
                    .order_by(GuardrailRule.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def update_rule(self, project_id: str, rule_id: str, **updates: Any) -> GuardrailRule:
        rule = await self.get_rule(project_id, rule_id)
        for key, value in updates.items():
            if value is not None and hasattr(rule, key):
                setattr(rule, key, value.value if hasattr(value, "value") else value)
        await self.db.flush()
        return rule

    async def delete_rule(self, project_id: str, rule_id: str) -> None:
        rule = await self.get_rule(project_id, rule_id)
        await self.db.delete(rule)
        await self.db.flush()

    async def enabled_rules(self, project_id: str) -> list[GuardrailRule]:
        rows = (
            (
                await self.db.execute(
                    select(GuardrailRule).where(
                        GuardrailRule.project_id == str(project_id), GuardrailRule.enabled.is_(True)
                    )
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    def scan_only(self, text: str, rules: list[GuardrailRule]):
        return self.engine.scan(text, list(rules))

    async def scan_and_record(
        self,
        *,
        org_id: str,
        project_id: str,
        text: str,
        trace_id: str | None = None,
        record: bool = True,
    ) -> tuple[Any, GuardrailDecision | None]:
        rules = await self.enabled_rules(project_id)
        result = self.engine.scan(text, rules)
        decision = None
        if record:
            primary_rule = result.findings[0].rule_id if result.findings else None
            decision = GuardrailDecision(
                id=str(uuid.uuid4()),
                org_id=str(org_id),
                project_id=str(project_id),
                rule_id=str(primary_rule) if primary_rule else None,
                trace_id=trace_id,
                action_taken=result.action,
                score=result.score,
                input_hash=result.input_hash,
                matched_patterns=[f.to_dict() for f in result.findings],
                redacted_text=result.redacted_text,
                details={
                    "finding_count": len(result.findings),
                    "kinds": sorted({f.kind for f in result.findings}),
                },
            )
            self.db.add(decision)
            await self.db.flush()
        return result, decision

    async def list_decisions(
        self, project_id: str, *, limit: int = 50, offset: int = 0
    ) -> list[GuardrailDecision]:
        rows = (
            (
                await self.db.execute(
                    select(GuardrailDecision)
                    .where(GuardrailDecision.project_id == str(project_id))
                    .order_by(GuardrailDecision.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            )
            .scalars()
            .all()
        )
        return list(rows)
