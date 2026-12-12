"""Project service for project operations."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Environment, Project
from app.repositories.organization import OrganizationRepository
from app.repositories.project import ProjectRepository


class ProjectService:
    """Service for project-related operations."""

    def __init__(self, db: AsyncSession):
        self.project_repo = ProjectRepository(db)
        self.org_repo = OrganizationRepository(db)

    async def create_project(
        self,
        org_id: uuid.UUID,
        name: str,
        description: str | None = None,
        environment: Environment = Environment.DEVELOPMENT,
    ) -> Project:
        """Create a new project in an organization."""
        return await self.project_repo.create(
            org_id=org_id,
            name=name,
            description=description,
            environment=environment,
        )

    async def get_project(
        self, project_id: uuid.UUID, org_id: uuid.UUID | None = None
    ) -> Project | None:
        """Get project by ID, optionally scoped to organization."""
        if org_id:
            project = await self.project_repo.get_by_id_with_org(project_id)
            if project and project.org_id != str(org_id):
                return None
            return project
        return await self.project_repo.get_by_id(project_id)

    async def list_projects(self, org_id: uuid.UUID, limit: int = 100, offset: int = 0) -> dict:
        """List all projects in an organization."""
        projects = await self.project_repo.list_by_org(org_id, limit=limit, offset=offset)

        result = []
        for p in projects:
            result.append(
                {
                    "id": p.id,
                    "name": p.name,
                    "description": p.description,
                    "environment": p.environment,
                    "created_at": p.created_at,
                    "updated_at": p.updated_at,
                }
            )
        return {"projects": result, "total": len(result)}

    async def update_project(
        self,
        project_id: uuid.UUID,
        name: str | None = None,
        description: str | None = None,
        environment: Environment | None = None,
    ) -> Project:
        """Update project details."""
        update_data = {}
        if name is not None:
            update_data["name"] = name
        if description is not None:
            update_data["description"] = description
        if environment is not None:
            update_data["environment"] = environment

        project = await self.project_repo.update(project_id, **update_data)
        if project is None:
            from app.core.exceptions import NotFoundError

            raise NotFoundError("Project not found")
        return project

    async def delete_project(self, project_id: uuid.UUID) -> None:
        """Delete a project."""
        await self.project_repo.delete(project_id)
