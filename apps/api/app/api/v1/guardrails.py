"""Guardrail rule + scan endpoints (project-scoped)."""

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
    CreateGuardrailRuleRequest,
    GuardrailDecisionResponse,
    GuardrailFindingResponse,
    GuardrailRuleResponse,
    GuardrailScanRequest,
    GuardrailScanResponse,
    UpdateGuardrailRuleRequest,
)
from app.services.audit import AuditService
from app.services.guardrail import GUARDRAIL_ACTIONS, GUARDRAIL_KINDS, GuardrailService

router = APIRouter()


def _validate_kind_action(kind: str, action: str) -> None:
    if kind not in GUARDRAIL_KINDS:
        raise ValidationError(
            f"Invalid guardrail kind '{kind}'. Allowed: {sorted(GUARDRAIL_KINDS)}"
        )
    if action not in GUARDRAIL_ACTIONS:
        raise ValidationError(
            f"Invalid guardrail action '{action}'. Allowed: {sorted(GUARDRAIL_ACTIONS)}"
        )


@router.post(
    "/{project_id}/guardrails/rules",
    response_model=GuardrailRuleResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_guardrail_rule(
    payload: CreateGuardrailRuleRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    _validate_kind_action(payload.kind, payload.action)
    svc = GuardrailService(db)
    rule = await svc.create_rule(
        org_id=str(project.org_id),
        project_id=str(project.id),
        created_by=str(current_user.id),
        name=payload.name,
        kind=payload.kind,
        action=payload.action,
        severity=payload.severity,
        config=payload.config,
        enabled=payload.enabled,
    )
    AuditService(db).add_event(
        action="guardrail.rule_created",
        resource_type="guardrail_rule",
        resource_id=rule.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": rule.name, "kind": rule.kind, "action": rule.action},
    )
    await db.commit()
    await db.refresh(rule)
    return GuardrailRuleResponse.model_validate(rule)


@router.get("/{project_id}/guardrails/rules", response_model=list[GuardrailRuleResponse])
async def list_guardrail_rules(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_read")
    rows = await GuardrailService(db).list_rules(str(project.id))
    return [GuardrailRuleResponse.model_validate(r) for r in rows]


@router.patch("/{project_id}/guardrails/rules/{rule_id}", response_model=GuardrailRuleResponse)
async def update_guardrail_rule(
    rule_id: uuid.UUID,
    payload: UpdateGuardrailRuleRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    if payload.kind is not None and payload.kind not in GUARDRAIL_KINDS:
        raise ValidationError(f"Invalid guardrail kind '{payload.kind}'")
    if payload.action is not None and payload.action not in GUARDRAIL_ACTIONS:
        raise ValidationError(f"Invalid guardrail action '{payload.action}'")
    svc = GuardrailService(db)
    updates = dict(payload.model_dump(exclude_unset=True))
    rule = await svc.update_rule(str(project.id), str(rule_id), **updates)
    AuditService(db).add_event(
        action="guardrail.rule_updated",
        resource_type="guardrail_rule",
        resource_id=rule.id,
        org_id=project.org_id,
        project_id=project.id,
        actor_type="user",
        actor_id=current_user.id,
        outcome="success",
        request_id=request_id_var.get(),
        sanitized_metadata={"name": rule.name, "kind": rule.kind, "enabled": rule.enabled},
    )
    await db.commit()
    await db.refresh(rule)
    return GuardrailRuleResponse.model_validate(rule)


@router.delete("/{project_id}/guardrails/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_guardrail_rule(
    rule_id: uuid.UUID,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_write_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await check_rate_limit(request, response, "management_write")
    svc = GuardrailService(db)
    rule = await svc.get_rule(str(project.id), str(rule_id))
    name = rule.name
    await svc.delete_rule(str(project.id), str(rule_id))
    AuditService(db).add_event(
        action="guardrail.rule_deleted",
        resource_type="guardrail_rule",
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


@router.post("/{project_id}/guardrails/scan", response_model=GuardrailScanResponse)
async def scan_guardrails(
    payload: GuardrailScanRequest,
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Scan text against the project's enabled guardrail rules; persist the decision (hash only)."""
    await check_rate_limit(request, response, "management_read")
    svc = GuardrailService(db)
    result, decision = await svc.scan_and_record(
        org_id=str(project.org_id),
        project_id=str(project.id),
        text=payload.text,
        trace_id=payload.trace_id,
        record=payload.record,
    )
    if payload.record:
        AuditService(db).add_event(
            action="guardrail.scanned",
            resource_type="guardrail_decision",
            resource_id=decision.id if decision else None,
            org_id=project.org_id,
            project_id=project.id,
            actor_type="user",
            actor_id=current_user.id,
            outcome="success",
            request_id=request_id_var.get(),
            sanitized_metadata={
                "action_taken": result.action,
                "finding_count": len(result.findings),
                "kinds": sorted({f.kind for f in result.findings}),
            },
        )
        await db.commit()
    return GuardrailScanResponse(
        action=result.action,
        score=result.score,
        blocked=result.blocked,
        allowed=result.allowed,
        findings=[GuardrailFindingResponse(**f.to_dict()) for f in result.findings],
        redacted_text=result.redacted_text,
        input_hash=result.input_hash,
        decision_id=decision.id if decision else None,
    )


@router.get("/{project_id}/guardrails/decisions", response_model=list[GuardrailDecisionResponse])
async def list_guardrail_decisions(
    request: Request,
    response: Response,
    project: Annotated[Project, Depends(require_path_project_read_access)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    await check_rate_limit(request, response, "management_read")
    rows = await GuardrailService(db).list_decisions(str(project.id), limit=limit, offset=offset)
    return [GuardrailDecisionResponse.model_validate(d) for d in rows]
