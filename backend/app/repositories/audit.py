import uuid

from sqlalchemy import select

from app.core.principal import Principal
from app.models.audit import AuditLog
from app.repositories.base import Repository


class AuditRepository(Repository[AuditLog]):
    model = AuditLog

    async def list_for_actor(self, principal: Principal, *, limit: int = 20) -> list[AuditLog]:
        stmt = (
            select(AuditLog)
            .where(AuditLog.actor_id == principal.user_id)
            .order_by(AuditLog.created_at.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def list_all(
        self, *, limit: int, offset: int, actor_id: uuid.UUID | None = None
    ) -> list[AuditLog]:
        stmt = select(AuditLog)
        if actor_id is not None:
            stmt = stmt.where(AuditLog.actor_id == actor_id)
        stmt = stmt.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars())
