"""Project repository for project data access."""

import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Environment, Project


class ProjectRepository:
    """Repository for Project entity."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, project_id: uuid.UUID) -> Project | None:
        """Get project by UUID."""
        result = await self.db.execute(select(Project).where(Project.id == str(project_id)))
        return result.scalar_one_or_none()

    async def get_by_id_with_org(self, project_id: uuid.UUID) -> Project | None:
        """Get project with organization loaded."""
        result = await self.db.execute(
            select(Project)
            .where(Project.id == str(project_id))
            .options(selectinload(Project.organization))
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        org_id: uuid.UUID,
        name: str,
        description: str | None = None,
        environment: Environment = Environment.DEVELOPMENT,
    ) -> Project:
        """Create a new project."""
        project = Project(
            id=str(uuid.uuid4()),
            org_id=str(org_id),
            name=name,
            description=description,
            environment=environment,
        )
        self.db.add(project)
        await self.db.commit()
        await self.db.refresh(project)
        return project

    async def list_by_org(
        self, org_id: uuid.UUID, limit: int = 100, offset: int = 0
    ) -> list[Project]:
        """List all projects in an organization."""
        result = await self.db.execute(
            select(Project)
            .where(Project.org_id == str(org_id))
            .order_by(Project.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return result.scalars().all()

    async def update(self, project_id: uuid.UUID, **kwargs) -> Project:
        """Update project fields."""
        await self.db.execute(update(Project).where(Project.id == str(project_id)).values(**kwargs))
        await self.db.commit()
        return await self.get_by_id(project_id)

    async def delete(self, project_id: uuid.UUID) -> None:
        """Delete project by UUID."""
        await self.db.execute(select(Project).where(Project.id == str(project_id)))
        await self.db.commit()
