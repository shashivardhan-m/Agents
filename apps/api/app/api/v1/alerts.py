"""Alert rule, incident and evaluation endpoints (project-scoped)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import (
    get_current_user,
    require_path_project_read_access,
    require_path_project_write_access,
)
from app.core.exceptions import ValidationError
from app.core.rate_limiter import check_rate_limit
from app.middleware import request_id_var
from app.models import Project, User
from app.schemas import (
    AlertEvaluateResponse,
    AlertIncidentResponse,
    AlertRuleCheckResponse,
    AlertRuleResponse,
    CreateAlertRuleRequest,
    UpdateAlertRuleRequest,
)
from app.services.alerts import ALERT_METRICS, AlertService
from app.services.audit import AuditService

router = APIRouter()


@router.post(
    "/{project_id}/alerts/rules",
    response_model=AlertRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_alert_rule(
    payload: CreateAlertRuleRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    if payload.metric not in ALERT_METRICS:
        raise ValidationError(
            f"Invalid alert metric '{payload.metric}'. Allowed: {sorted(ALERT_METRICS)}"
        )
    svc = AlertService(db)
    rule = await svc.create_rule(
        org_id=str(project.org_id),
        project_id=str(project.id),
        created_by=str(current_user.id),
        name=payload.name,
        metric=payload.metric,
        op=payload.operator,
        threshold=payload.threshold,
        window_minutes=payload.window_minutes,
        severity=payload.severity,
        channels=payload.channels,
        cooldown_minutes=payload.cooldown_minutes,
        enabled=payload.enabled,
    )
    AuditService(db).add_event(
        action="alert.rule_created",
        resource_type="alert_rule",
        resource_id=rule.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "name": rule.name,
            "metric": rule.metric,
            "operator": rule.operator,
            "threshold": float(rule.threshold),
        },
    )
    await db.commit()
    await db.refresh(rule)
    return AlertRuleResponse.model_validate(rule)


@router.get("/{project_id}/alerts/rules", response_model=list[AlertRuleResponse])
async def list_alert_rules(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    rows = await AlertService(db).list_rules(str(project.id))
    return [AlertRuleResponse.model_validate(r) for r in rows]


@router.patch("/{project_id}/alerts/rules/{rule_id}", response_model=AlertRuleResponse)
async def update_alert_rule(
    rule_id: uuid.UUID,
    payload: UpdateAlertRuleRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    if payload.metric is not None and payload.metric not in ALERT_METRICS:
        raise ValidationError(f"Invalid alert metric '{payload.metric}'")
    svc = AlertService(db)
    updates = dict(payload.model_dump(exclude_unset=True))
    rule = await svc.update_rule(str(project.id), str(rule_id), **updates)
    AuditService(db).add_event(
        action="alert.rule_updated",
        resource_type="alert_rule",
        resource_id=rule.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": rule.name, "metric": rule.metric, "enabled": rule.enabled},
    )
    await db.commit()
    await db.refresh(rule)
    return AlertRuleResponse.model_validate(rule)


@router.delete("/{project_id}/alerts/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alert_rule(
    rule_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    svc = AlertService(db)
    rule = await svc.get_rule(str(project.id), str(rule_id))
    name = rule.name
    await svc.delete_rule(str(project.id), str(rule_id))
    AuditService(db).add_event(
        action="alert.rule_deleted",
        resource_type="alert_rule",
        resource_id=rule_id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": name},
    )
    await db.commit()
    return None


@router.post("/{project_id}/alerts/evaluate", response_model=AlertEvaluateResponse)
async def evaluate_alerts(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Evaluate all enabled rules now; fire deduped incidents for breaches."""
    await check_rate_limit(request, response, "management_write")
    svc = AlertService(db)
    outcome = await svc.evaluate_rules(str(project.id), actor_id=str(current_user.id))
    AuditService(db).add_event(
        action="alert.evaluated",
        resource_type="alert_rule_evaluation",
        resource_id=None,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={
            "checked": len(outcome["checked"]),
            "fired_count": outcome["fired_count"],
        },
    )
    await db.commit()
    return AlertEvaluateResponse(
        checked=[AlertRuleCheckResponse(**c) for c in outcome["checked"]],
        fired_count=outcome["fired_count"],
        fired=[AlertIncidentResponse.model_validate(i) for i in outcome["fired"]],
        metrics_by_window=outcome["metrics_by_window"],
    )


@router.get("/{project_id}/alerts/incidents", response_model=list[AlertIncidentResponse])
async def list_alert_incidents(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    await check_rate_limit(request, response, "management_read")
    rows, _total = await AlertService(db).list_incidents(
        str(project.id), status=status_filter, limit=limit, offset=offset
    )
    return [AlertIncidentResponse.model_validate(i) for i in rows]


@router.post(
    "/{project_id}/alerts/incidents/{incident_id}/acknowledge", response_model=AlertIncidentResponse
)
async def acknowledge_incident(
    incident_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    svc = AlertService(db)
    incident = await svc.ack_incident(str(project.id), str(incident_id), str(current_user.id))
    AuditService(db).add_event(
        action="alert.acknowledged",
        resource_type="alert_incident",
        resource_id=incident.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"status": incident.status},
    )
    await db.commit()
    await db.refresh(incident)
    return AlertIncidentResponse.model_validate(incident)


@router.post(
    "/{project_id}/alerts/incidents/{incident_id}/resolve", response_model=AlertIncidentResponse
)
async def resolve_incident(
    incident_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    svc = AlertService(db)
    incident = await svc.resolve_incident(str(project.id), str(incident_id))
    AuditService(db).add_event(
        action="alert.resolved",
        resource_type="alert_incident",
        resource_id=incident.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"status": incident.status},
    )
    await db.commit()
    await db.refresh(incident)
    return AlertIncidentResponse.model_validate(incident)
