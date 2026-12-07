import uuid

from sqlalchemy import func, select

from app.models.user import User
from app.repositories.base import Repository


class UserRepository(Repository[User]):
    model = User

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        stmt = select(User).where(User.id == user_id, User.deleted_at.is_(None))
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(User.email == email.lower(), User.deleted_at.is_(None))
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_all(self, *, limit: int, offset: int, query: str | None = None) -> list[User]:
        stmt = select(User).where(User.deleted_at.is_(None))
        if query:
            like = f"%{query.lower()}%"
            stmt = stmt.where(User.email.like(like) | func.lower(User.full_name).like(like))
        stmt = stmt.order_by(User.created_at.desc()).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars())

    async def count_active(self) -> int:
        stmt = select(func.count()).select_from(User).where(User.deleted_at.is_(None))
        return int((await self.session.execute(stmt)).scalar_one())

    async def count_admins(self) -> int:
        stmt = (
            select(func.count())
            .select_from(User)
            .where(User.deleted_at.is_(None), User.role == "admin", User.is_active.is_(True))
        )
        return int((await self.session.execute(stmt)).scalar_one())
