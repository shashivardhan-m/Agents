"""Prompt management service: templates, immutable versions, rendering."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.models import PromptTemplate, PromptVersion
from app.services.evaluation import canonical_item_hash

_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


def extract_variables(template_text: str) -> list[str]:
    seen: list[str] = []
    for m in _VAR_RE.findall(template_text or ""):
        if m not in seen:
            seen.append(m)
    return seen


def render_prompt(template_text: str, variables: dict[str, Any] | None) -> str:
    """Render {{var}} placeholders; missing variables are an error, never silent."""
    values = variables or {}

    def _sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            raise ValidationError(f"Missing prompt variable '{key}'")
        return str(values[key])

    return _VAR_RE.sub(_sub, template_text or "")


def prompt_content_hash(template_text: str, model_params: dict[str, Any] | None) -> str:
    return canonical_item_hash([{"template": template_text, "params": model_params or {}}])


class PromptService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_prompt(
        self,
        *,
        org_id: str,
        project_id: str,
        created_by: str | None,
        name: str,
        description: str | None,
        template_text: str,
        model_params: dict[str, Any] | None = None,
        changelog: str | None = None,
    ) -> tuple[PromptTemplate, PromptVersion]:
        existing = (
            await self.db.execute(
                select(PromptTemplate).where(
                    PromptTemplate.project_id == str(project_id), PromptTemplate.name == name
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ConflictError(f"Prompt named '{name}' already exists in this project")
        prompt = PromptTemplate(
            id=str(uuid.uuid4()),
            org_id=str(org_id),
            project_id=str(project_id),
            name=name,
            description=description,
            created_by=str(created_by) if created_by else None,
        )
        self.db.add(prompt)
        await self.db.flush()
        version = await self._add_version(
            prompt, created_by, template_text, model_params, changelog, activate=True
        )
        return prompt, version

    async def _add_version(
        self,
        prompt: PromptTemplate,
        created_by: str | None,
        template_text: str,
        model_params: dict[str, Any] | None,
        changelog: str | None,
        *,
        activate: bool = False,
    ) -> PromptVersion:
        max_version = (
            await self.db.execute(
                select(func.max(PromptVersion.version)).where(PromptVersion.prompt_id == prompt.id)
            )
        ).scalar_one()
        next_version = int(max_version or 0) + 1
        version = PromptVersion(
            id=str(uuid.uuid4()),
            prompt_id=prompt.id,
            version=next_version,
            template_text=template_text,
            variables=extract_variables(template_text),
            model_params=model_params or {},
            changelog=changelog,
            content_hash=prompt_content_hash(template_text, model_params),
            is_active=activate,
            created_by=str(created_by) if created_by else None,
        )
        self.db.add(version)
        await self.db.flush()
        return version

    async def add_version(
        self,
        *,
        project_id: str,
        prompt_id: str,
        created_by: str | None,
        template_text: str,
        model_params: dict[str, Any] | None = None,
        changelog: str | None = None,
        activate: bool = False,
    ) -> PromptVersion:
        prompt = await self.get_prompt(project_id, prompt_id)
        if activate:
            await self._deactivate_all(prompt.id)
        return await self._add_version(
            prompt, created_by, template_text, model_params, changelog, activate=activate
        )

    async def _deactivate_all(self, prompt_id: str) -> None:
        rows = (
            (
                await self.db.execute(
                    select(PromptVersion).where(PromptVersion.prompt_id == prompt_id)
                )
            )
            .scalars()
            .all()
        )
        for r in rows:
            r.is_active = False
        await self.db.flush()

    async def get_prompt(self, project_id: str, prompt_id: str) -> PromptTemplate:
        prompt = (
            await self.db.execute(
                select(PromptTemplate).where(
                    PromptTemplate.id == prompt_id, PromptTemplate.project_id == str(project_id)
                )
            )
        ).scalar_one_or_none()
        if prompt is None:
            raise NotFoundError("Prompt not found")
        return prompt

    async def list_prompts(self, project_id: str) -> list[PromptTemplate]:
        rows = (
            (
                await self.db.execute(
                    select(PromptTemplate)
                    .where(PromptTemplate.project_id == str(project_id))
                    .order_by(PromptTemplate.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def list_versions(self, project_id: str, prompt_id: str) -> list[PromptVersion]:
        await self.get_prompt(project_id, prompt_id)
        rows = (
            (
                await self.db.execute(
                    select(PromptVersion)
                    .where(PromptVersion.prompt_id == prompt_id)
                    .order_by(PromptVersion.version.desc())
                )
            )
            .scalars()
            .all()
        )
        return list(rows)

    async def get_version(self, project_id: str, prompt_id: str, version_id: str) -> PromptVersion:
        await self.get_prompt(project_id, prompt_id)
        ver = (
            await self.db.execute(
                select(PromptVersion).where(
                    PromptVersion.id == version_id, PromptVersion.prompt_id == prompt_id
                )
            )
        ).scalar_one_or_none()
        if ver is None:
            raise NotFoundError("Prompt version not found")
        return ver

    async def activate_version(
        self, project_id: str, prompt_id: str, version_id: str
    ) -> PromptVersion:
        ver = await self.get_version(project_id, prompt_id, version_id)
        await self._deactivate_all(prompt_id)
        ver.is_active = True
        await self.db.flush()
        return ver

    async def active_version(self, project_id: str, prompt_id: str) -> PromptVersion | None:
        await self.get_prompt(project_id, prompt_id)
        ver = (
            await self.db.execute(
                select(PromptVersion).where(
                    PromptVersion.prompt_id == prompt_id, PromptVersion.is_active.is_(True)
                )
            )
        ).scalar_one_or_none()
        return ver
