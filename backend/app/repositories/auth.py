import uuid
from datetime import datetime

from sqlalchemy import select, update

from app.core.security import utcnow
from app.models.auth import OneTimeToken, RefreshToken, UserSession
from app.repositories.base import Repository


class SessionRepository(Repository[UserSession]):
    model = UserSession

    async def get(self, session_id: uuid.UUID) -> UserSession | None:
        return await self.session.get(UserSession, session_id)

    async def get_active(self, session_id: uuid.UUID) -> UserSession | None:
        stmt = select(UserSession).where(
            UserSession.id == session_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > utcnow(),
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_active_for_user(self, user_id: uuid.UUID) -> list[UserSession]:
        stmt = (
            select(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > utcnow(),
            )
            .order_by(UserSession.last_used_at.desc())
        )
        return list((await self.session.execute(stmt)).scalars())

    async def revoke(self, session_id: uuid.UUID, reason: str) -> None:
        await self.session.execute(
            update(UserSession)
            .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=utcnow(), revoked_reason=reason)
        )

    async def revoke_all_for_user(
        self, user_id: uuid.UUID, reason: str, *, except_session: uuid.UUID | None = None
    ) -> None:
        stmt = update(UserSession).where(
            UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
        )
        if except_session is not None:
            stmt = stmt.where(UserSession.id != except_session)
        await self.session.execute(stmt.values(revoked_at=utcnow(), revoked_reason=reason))


class RefreshTokenRepository(Repository[RefreshToken]):
    model = RefreshToken

    async def get_by_hash_for_update(self, token_hash: str) -> RefreshToken | None:
        # Row lock prevents two concurrent refreshes from both succeeding.
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()


class OneTimeTokenRepository(Repository[OneTimeToken]):
    model = OneTimeToken

    async def get_valid_for_update(self, token_hash: str, purpose: str) -> OneTimeToken | None:
        stmt = (
            select(OneTimeToken)
            .where(
                OneTimeToken.token_hash == token_hash,
                OneTimeToken.purpose == purpose,
                OneTimeToken.used_at.is_(None),
                OneTimeToken.expires_at > utcnow(),
            )
            .with_for_update()
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def invalidate_for_user(self, user_id: uuid.UUID, purpose: str, at: datetime) -> None:
        await self.session.execute(
            update(OneTimeToken)
            .where(
                OneTimeToken.user_id == user_id,
                OneTimeToken.purpose == purpose,
                OneTimeToken.used_at.is_(None),
            )
            .values(used_at=at)
        )
