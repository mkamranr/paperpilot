"""Repository base classes.

`OwnedRepository` is the single place where tenant scoping is applied. Every model that belongs
to a user (documents, conversations, comparisons ... from Milestone 2 onwards) must expose
`owner_id` and `organization_id` columns and be accessed through a subclass of it. There is
deliberately no unscoped `get(id)` on owned repositories.
"""

import uuid
from typing import Any, Generic, TypeVar

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.principal import Principal
from app.db.base import Base

ModelT = TypeVar("ModelT", bound=Base)


class Repository(Generic[ModelT]):
    model: type[ModelT]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, obj: ModelT) -> ModelT:
        self.session.add(obj)
        await self.session.flush()
        return obj


class OwnedRepository(Repository[ModelT]):
    """Repository for user-owned resources. All reads go through `scoped()`."""

    def scoped(self, principal: Principal, *criteria: Any) -> Select[tuple[ModelT]]:
        model: Any = self.model
        owner_clause = model.owner_id == principal.user_id
        if principal.organization_id is not None:
            owner_clause = or_(owner_clause, model.organization_id == principal.organization_id)
        stmt = select(self.model).where(owner_clause, *criteria)
        if hasattr(model, "deleted_at"):
            stmt = stmt.where(model.deleted_at.is_(None))
        return stmt

    async def get_for(self, principal: Principal, obj_id: uuid.UUID) -> ModelT:
        """Return the object if the principal may access it; otherwise 404 (never 403),
        so the existence of other users' resources is not revealed."""
        model: Any = self.model
        result = await self.session.execute(self.scoped(principal, model.id == obj_id))
        obj = result.scalar_one_or_none()
        if obj is None:
            raise NotFoundError()
        return obj

    async def list_for(
        self, principal: Principal, *, limit: int = 50, offset: int = 0
    ) -> list[ModelT]:
        model: Any = self.model
        stmt = self.scoped(principal).order_by(model.created_at.desc()).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars())
