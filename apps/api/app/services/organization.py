"""Organization service for tenant operations."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MembershipStatus, Organization, OrganizationMembership, Role
from app.repositories.organization import OrganizationRepository
from app.repositories.project import ProjectRepository
from app.repositories.user import UserRepository


class OrganizationService:
    """Service for organization-related operations."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.org_repo = OrganizationRepository(db)
        self.project_repo = ProjectRepository(db)
        self.user_repo = UserRepository(db)

    async def create_organization(
        self,
        name: str,
        slug: str,
        owner_id: uuid.UUID,
    ) -> Organization:
        """Create a new organization and add owner as member."""
        existing = await self.org_repo.get_by_slug(slug)
        if existing is not None:
            from app.core.exceptions import ConflictError

            raise ConflictError("Organization slug already exists")

        org = Organization(id=str(uuid.uuid4()), name=name, slug=slug)
        self.db.add(org)
        await self.db.flush()

        membership = OrganizationMembership(
            user_id=str(owner_id),
            org_id=str(org.id),
            role=Role.OWNER,
            status=MembershipStatus.ACTIVE,
        )
        self.db.add(membership)
        await self.db.commit()
        await self.db.refresh(org)

        return org

    async def get_user_organizations(self, user_id: uuid.UUID) -> dict:
        """Get all organizations a user belongs to with membership info."""
        memberships = await self.org_repo.list_user_organizations(user_id)

        result = []
        for m in memberships:
            org = m.organization
            result.append(
                {
                    "id": org.id,
                    "name": org.name,
                    "slug": org.slug,
                    "role": m.role,
                    "status": m.status,
                    "created_at": org.created_at,
                }
            )
        return {"organizations": result, "total": len(result)}

    async def get_organization(self, org_id: uuid.UUID) -> Organization | None:
        """Get organization by ID."""
        return await self.org_repo.get_by_id(org_id)

    async def update_organization(
        self,
        org_id: uuid.UUID,
        name: str | None = None,
        slug: str | None = None,
    ) -> Organization:
        """Update organization details."""
        org = await self.org_repo.get_by_id(org_id)
        if org is None:
            from app.core.exceptions import NotFoundError

            raise NotFoundError("Organization not found")

        if name:
            org.name = name
        if slug and slug != org.slug:
            existing = await self.org_repo.get_by_slug(slug)
            if existing is not None and str(existing.id) != str(org_id):
                from app.core.exceptions import ConflictError

                raise ConflictError("Organization slug already exists")
            org.slug = slug

        await self.db.commit()
        await self.db.refresh(org)
        return org

    async def list_projects(
        self, org_id: uuid.UUID, user_id: uuid.UUID, role: Role | None = None
    ) -> dict:
        """List projects in an organization."""
        projects = await self.project_repo.list_by_org(org_id)

        result = []
        for p in projects:
            result.append(
                {
                    "id": p.id,
                    "name": p.name,
                    "description": p.description,
                    "environment": p.environment,
                    "created_at": p.created_at,
                }
            )
        return {"projects": result, "total": len(result)}
