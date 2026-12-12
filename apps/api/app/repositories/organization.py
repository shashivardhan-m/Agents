"""Organization repository for tenant data access."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import MembershipStatus, Organization, OrganizationMembership, Role


class OrganizationRepository:
    """Repository for Organization entity."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, org_id: uuid.UUID) -> Organization | None:
        """Get organization by UUID."""
        result = await self.db.execute(select(Organization).where(Organization.id == str(org_id)))
        return result.scalar_one_or_none()

    async def get_by_slug(self, slug: str) -> Organization | None:
        """Get organization by unique slug."""
        result = await self.db.execute(select(Organization).where(Organization.slug == slug))
        return result.scalar_one_or_none()

    async def delete(self, org_id: uuid.UUID) -> None:
        """Delete organization by UUID."""
        await self.db.execute(select(Organization).where(Organization.id == str(org_id)))
        await self.db.commit()

    async def list_user_organizations(self, user_id: uuid.UUID) -> list[OrganizationMembership]:
        """List all organizations a user belongs to with membership details."""
        result = await self.db.execute(
            select(OrganizationMembership)
            .where(OrganizationMembership.user_id == str(user_id))
            .where(OrganizationMembership.status == MembershipStatus.ACTIVE)
            .options(selectinload(OrganizationMembership.organization))
        )
        return result.scalars().all()

    async def get_user_org_membership(
        self, user_id: uuid.UUID, org_id: uuid.UUID
    ) -> OrganizationMembership | None:
        """Get specific user's membership in an organization."""
        result = await self.db.execute(
            select(OrganizationMembership)
            .where(OrganizationMembership.user_id == str(user_id))
            .where(OrganizationMembership.org_id == str(org_id))
        )
        return result.scalar_one_or_none()

    async def add_member(
        self,
        org_id: uuid.UUID,
        user_id: uuid.UUID,
        role: Role = Role.DEVELOPER,
        status: MembershipStatus = MembershipStatus.ACTIVE,
    ) -> OrganizationMembership:
        """Add user as member of organization."""
        membership = OrganizationMembership(
            user_id=str(user_id),
            org_id=str(org_id),
            role=role,
            status=status,
        )
        self.db.add(membership)
        await self.db.commit()
        await self.db.refresh(membership)
        return membership
