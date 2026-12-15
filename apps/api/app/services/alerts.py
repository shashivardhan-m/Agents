"""Alerting service: metric rules, condition evaluation, incident lifecycle."""

from __future__ import annotations

import operator
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError
from app.models import (
    AlertIncident,
    AlertRule,
    EvalResult,
    EvalRun,
    GuardrailDecision,
    Trace,
)
from app.services.notifications import (
    NotificationPayload,
    NotificationService,
    create_notification_service_from_settings,
)

ALERT_METRICS = frozenset(
    {
        "eval_pass_rate",
        "eval_mean_score",
        "grounding_rate",
        "guardrail_block_rate",
        "guardrail_decisions",
        "trace_error_rate",
        "failed_eval_runs",
    }
)
ALERT_OPERATORS = frozenset({"lt", "lte", "gt", "gte", "eq", "ne"})
_OPS = {
    "lt": operator.lt,
    "lte": operator.le,
    "gt": operator.gt,
    "gte": operator.ge,
    "eq": operator.eq,
    "ne": operator.ne,
}


def evaluate_condition(value: float | None, op: str, threshold: float) -> bool:
    """True when the metric breaches the threshold. Missing data never breaches."""
    if value is None:
        return False
    fn = _OPS.get(op)
    if fn is None:
        raise ValueError(f"Unknown alert operator '{op}'")
    return bool(fn(float(value), float(threshold)))


def should_fire(
    rule_like: Any,
    value: float | None,
    *,
    open_incident_exists: bool,
    last_fired_at: datetime | None,
    now: datetime,
) -> bool:
    """Cooldown + dedupe: don't re-fire while an incident is open or within cooldown."""
    breached = evaluate_condition(
        value,
        str(
            getattr(rule_like, "operator", "lt")
            if not isinstance(rule_like, dict)
            else rule_like.get("operator", "lt")
        ),
        float(
            getattr(rule_like, "threshold", 0)
            if not isinstance(rule_like, dict)
            else rule_like.get("threshold", 0)
        ),
    )
    if not breached:
        return False
    if open_incident_exists:
        return False
    cooldown = int(
        getattr(rule_like, "cooldown_minutes", 60)
        if not isinstance(rule_like, dict)
        else rule_like.get("cooldown_minutes", 60)
    )
    if last_fired_at is not None:
        last = last_fired_at if last_fired_at.tzinfo else last_fired_at.replace(tzinfo=UTC)
        if now - last < timedelta(minutes=cooldown):
            return False
    return True


class AlertService:
    def __init__(self, db: AsyncSession, notification_service: NotificationService | None = None):
        self.db = db
        self.notification_service = (
            notification_service or create_notification_service_from_settings()
        )

    async def create_rule(
        self,
        *,
        org_id: str,
        project_id: str,
        created_by: str | None,
        name: str,
        metric: str,
        op: str,
        threshold: float,
        window_minutes: int,
        severity: str,
        channels: list[Any] | None,
        cooldown_minutes: int,
        enabled: bool = True,
    ) -> AlertRule:
        rule = AlertRule(
            id=str(uuid.uuid4()),
            org_id=str(org_id),
            project_id=str(project_id),
            name=name,
            metric=metric,
            operator=op,
            threshold=float(threshold),
            window_minutes=int(window_minutes),
            severity=severity,
            channels=channels or ["in_app"],
            cooldown_minutes=int(cooldown_minutes),
            enabled=enabled,
            created_by=str(created_by) if created_by else None,
        )
        self.db.add(rule)
        await self.db.flush()
        return rule

    async def get_rule(self, project_id: str, rule_id: str) -> AlertRule:
        rule = (
            await self.db.execute(
                select(AlertRule).where(
                    AlertRule.id == rule_id, AlertRule.project_id == str(project_id)
                )
            )
        ).scalar_one_or_none()
        if rule is None:
            raise NotFoundError("Alert rule not found")
        return rule

    async def list_rules(self, project_id: str) -> list[AlertRule]:
        rows = (
            (
                await self.db.execute(
                    select(AlertRule)
                    .where(AlertRule.project_id == str(project_id))
                    .order_by(AlertRule.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def update_rule(self, project_id: str, rule_id: str, **updates: Any) -> AlertRule:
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

    async def compute_metrics(
        self, project_id: str, window_minutes: int = 60
    ) -> dict[str, float | None]:
        since = datetime.now(UTC) - timedelta(minutes=int(window_minutes))
        pid = str(project_id)

        decided_total = int(
            (
                await self.db.execute(
                    select(func.count(EvalResult.id)).where(
                        EvalResult.project_id == pid,
                        EvalResult.passed.is_not(None),
                        EvalResult.created_at >= since,
                    )
                )
            ).scalar_one()
            or 0
        )
        passed_total = int(
            (
                await self.db.execute(
                    select(func.count(EvalResult.id)).where(
                        EvalResult.project_id == pid,
                        EvalResult.passed.is_(True),
                        EvalResult.created_at >= since,
                    )
                )
            ).scalar_one()
            or 0
        )
        mean_score = (
            await self.db.execute(
                select(func.avg(EvalResult.score)).where(
                    EvalResult.project_id == pid,
                    EvalResult.score.is_not(None),
                    EvalResult.created_at >= since,
                )
            )
        ).scalar_one()
        grounding_mean = (
            await self.db.execute(
                select(func.avg(EvalResult.score)).where(
                    EvalResult.project_id == pid,
                    EvalResult.score.is_not(None),
                    EvalResult.evaluator_type.in_(["grounding", "faithfulness"]),
                    EvalResult.created_at >= since,
                )
            )
        ).scalar_one()

        gd_total = int(
            (
                await self.db.execute(
                    select(func.count(GuardrailDecision.id)).where(
                        GuardrailDecision.project_id == pid, GuardrailDecision.created_at >= since
                    )
                )
            ).scalar_one()
            or 0
        )
        gd_blocked = int(
            (
                await self.db.execute(
                    select(func.count(GuardrailDecision.id)).where(
                        GuardrailDecision.project_id == pid,
                        GuardrailDecision.created_at >= since,
                        GuardrailDecision.action_taken == "block",
                    )
                )
            ).scalar_one()
            or 0
        )
        trace_total = int(
            (
                await self.db.execute(
                    select(func.count(Trace.trace_id)).where(
                        Trace.project_id == pid, Trace.created_at >= since
                    )
                )
            ).scalar_one()
            or 0
        )
        trace_errors = int(
            (
                await self.db.execute(
                    select(func.count(Trace.trace_id)).where(
                        Trace.project_id == pid, Trace.created_at >= since, Trace.status == "error"
                    )
                )
            ).scalar_one()
            or 0
        )
        failed_runs = int(
            (
                await self.db.execute(
                    select(func.count(EvalRun.id)).where(
                        EvalRun.project_id == pid,
                        EvalRun.created_at >= since,
                        EvalRun.status == "failed",
                    )
                )
            ).scalar_one()
            or 0
        )
        return {
            "eval_pass_rate": round(passed_total / decided_total, 6) if decided_total else None,
            "eval_mean_score": round(float(mean_score), 6) if mean_score is not None else None,
            "grounding_rate": round(float(grounding_mean), 6)
            if grounding_mean is not None
            else None,
            "guardrail_block_rate": round(gd_blocked / gd_total, 6) if gd_total else None,
            "guardrail_decisions": float(gd_total),
            "trace_error_rate": round(trace_errors / trace_total, 6) if trace_total else None,
            "failed_eval_runs": float(failed_runs),
        }

    async def evaluate_rules(
        self, project_id: str, *, actor_id: str | None = None, send_notifications: bool = True
    ) -> dict[str, Any]:
        """Evaluate all enabled rules once; create deduped/cooldown-respecting incidents."""
        rules = [r for r in await self.list_rules(project_id) if r.enabled]
        now = datetime.now(UTC)
        fired: list[AlertIncident] = []
        checked: list[dict[str, Any]] = []
        metrics_cache: dict[int, dict[str, float | None]] = {}
        for rule in rules:
            window = int(rule.window_minutes or 60)
            if window not in metrics_cache:
                metrics_cache[window] = await self.compute_metrics(project_id, window)
            value = metrics_cache[window].get(rule.metric)
            open_exists = (
                await self.db.execute(
                    select(func.count(AlertIncident.id)).where(
                        AlertIncident.alert_rule_id == rule.id,
                        AlertIncident.status.in_(["firing", "acknowledged"]),
                    )
                )
            ).scalar_one() or 0
            last_incident = (
                await self.db.execute(
                    select(AlertIncident.fired_at)
                    .where(AlertIncident.alert_rule_id == rule.id)
                    .order_by(AlertIncident.fired_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            breached = evaluate_condition(value, rule.operator, float(rule.threshold))
            will_fire = should_fire(
                rule,
                value,
                open_incident_exists=bool(open_exists),
                last_fired_at=last_incident,
                now=now,
            )
            checked.append(
                {
                    "rule_id": str(rule.id),
                    "name": rule.name,
                    "metric": rule.metric,
                    "operator": rule.operator,
                    "threshold": float(rule.threshold),
                    "value": value,
                    "breached": breached,
                    "fired": will_fire,
                    "window_minutes": window,
                }
            )
            if will_fire:
                incident = AlertIncident(
                    id=str(uuid.uuid4()),
                    alert_rule_id=str(rule.id),
                    org_id=str(rule.org_id),
                    project_id=str(project_id),
                    status="firing",
                    metric_value=float(value) if value is not None else None,
                    threshold=float(rule.threshold),
                    severity=rule.severity,
                    payload={
                        "metric": rule.metric,
                        "operator": rule.operator,
                        "threshold": float(rule.threshold),
                        "value": value,
                        "channels": rule.channels or ["in_app"],
                        "window_minutes": window,
                        "evaluated_at": now.isoformat(),
                    },
                    fired_at=now,
                )
                self.db.add(incident)
                await self.db.flush()
                fired.append(incident)

                # Send notifications
                if send_notifications:
                    notification_payload = NotificationPayload(
                        alert_id=incident.id,
                        alert_name=rule.name,
                        severity=rule.severity,
                        metric=rule.metric,
                        value=value,
                        threshold=float(rule.threshold),
                        operator=rule.operator,
                        project_id=str(project_id),
                        org_id=str(rule.org_id),
                        fired_at=now,
                        message=(
                            f"Alert '{rule.name}' fired: {rule.metric} "
                            f"{rule.operator} {rule.threshold} (current: {value})"
                        ),
                        details={
                            "rule_id": str(rule.id),
                            "window_minutes": window,
                            "metric_value": value,
                            "threshold": float(rule.threshold),
                        },
                    )
                    try:
                        delivery = await self.notification_service.send_notification(
                            notification_payload,
                            rule.channels or [{"type": "in_app"}],
                        )
                        payload_copy = dict(incident.payload or {})
                        payload_copy["notification_delivery"] = delivery
                        incident.payload = payload_copy
                        await self.db.flush()
                    except Exception as exc:
                        payload_copy = dict(incident.payload or {})
                        payload_copy["notification_delivery"] = {
                            "all_succeeded": False,
                            "error": str(exc),
                        }
                        incident.payload = payload_copy
                        await self.db.flush()
        return {
            "checked": checked,
            "fired": fired,
            "fired_count": len(fired),
            "metrics_by_window": {str(k): v for k, v in metrics_cache.items()},
        }

    async def list_incidents(
        self, project_id: str, *, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[AlertIncident], int]:
        filters = [AlertIncident.project_id == str(project_id)]
        if status:
            filters.append(AlertIncident.status == status)
        total = int(
            (
                await self.db.execute(select(func.count(AlertIncident.id)).where(*filters))
            ).scalar_one()
            or 0
        )
        rows = (
            (
                await self.db.execute(
                    select(AlertIncident)
                    .where(*filters)
                    .order_by(AlertIncident.fired_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            )
            .scalars()
            .all()
        )
        return list(rows), total

    async def get_incident(self, project_id: str, incident_id: str) -> AlertIncident:
        inc = (
            await self.db.execute(
                select(AlertIncident).where(
                    AlertIncident.id == incident_id, AlertIncident.project_id == str(project_id)
                )
            )
        ).scalar_one_or_none()
        if inc is None:
            raise NotFoundError("Alert incident not found")
        return inc

    async def ack_incident(
        self, project_id: str, incident_id: str, actor_id: str | None
    ) -> AlertIncident:
        inc = await self.get_incident(project_id, incident_id)
        if inc.status == "resolved":
            raise ConflictError("Cannot acknowledge a resolved incident")
        inc.status = "acknowledged"
        inc.acked_at = inc.acked_at or datetime.now(UTC)
        inc.acked_by = str(actor_id) if actor_id else None
        await self.db.flush()
        return inc

    async def resolve_incident(self, project_id: str, incident_id: str) -> AlertIncident:
        inc = await self.get_incident(project_id, incident_id)
        inc.status = "resolved"
        inc.resolved_at = datetime.now(UTC)
        await self.db.flush()
        return inc
