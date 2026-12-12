"""User repository for user data access."""

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountStatus, User


class UserRepository:
    """Repository for User entity."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        """Get user by UUID."""
        result = await self.db.execute(select(User).where(User.id == str(user_id)))
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """Get user by email address."""
        result = await self.db.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def create(self, email: str, hashed_password: str, name: str | None = None) -> User:
        """Create a new user."""
        user = User(
            id=str(uuid.uuid4()),
            email=email.lower(),
            hashed_password=hashed_password,
            name=name,
        )
        self.db.add(user)
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def update_password(self, user_id: uuid.UUID, hashed_password: str) -> User:
        """Update user's password hash."""
        await self.db.execute(
            update(User).where(User.id == str(user_id)).values(hashed_password=hashed_password)
        )
        await self.db.commit()
        return await self.get_by_id(user_id)

    async def set_status(self, user_id: uuid.UUID, status: AccountStatus) -> User:
        """Update user account status."""
        await self.db.execute(update(User).where(User.id == str(user_id)).values(status=status))
        await self.db.commit()
        return await self.get_by_id(user_id)

    async def count(self) -> int:
        """Count total users."""
        result = await self.db.execute(select(func.count(User.id)))
        return result.scalar_one()
