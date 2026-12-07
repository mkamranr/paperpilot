import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, InvalidCredentialsError, NotFoundError
from app.core.principal import Principal
from app.core.security import utcnow, verify_password
from app.models.user import User
from app.repositories.audit import AuditRepository
from app.repositories.auth import SessionRepository
from app.repositories.documents import DocumentRepository
from app.repositories.users import UserRepository
from app.schemas.user import (
    AdminUpdateUserRequest,
    DashboardOut,
    QuickAction,
    UpdateProfileRequest,
)
from app.services.audit_service import AuditAction, AuditService


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserRepository(session)
        self.sessions = SessionRepository(session)
        self.audit_repo = AuditRepository(session)
        self.audit = AuditService(session)

    async def get_current(self, principal: Principal) -> User:
        user = await self.users.get_by_id(principal.user_id)
        if user is None:
            raise NotFoundError()
        return user

    async def update_profile(self, principal: Principal, data: UpdateProfileRequest) -> User:
        user = await self.get_current(principal)
        changes = data.model_dump(exclude_none=True)
        for field, value in changes.items():
            setattr(user, field, value.strip() if isinstance(value, str) else value)
        await self.audit.record(
            AuditAction.USER_PROFILE_UPDATED,
            actor_id=user.id,
            resource_type="user",
            resource_id=user.id,
            metadata={"fields": sorted(changes)},
        )
        return user

    async def delete_account(self, principal: Principal, password: str) -> None:
        """Soft-deletes the account, scrubs personal data and ends every session.

        From Milestone 2 this also enqueues deletion of the user's documents, vectors and files.
        """
        user = await self.get_current(principal)
        if not verify_password(password, user.password_hash):
            raise InvalidCredentialsError("Password is incorrect.")
        if user.is_admin and await self.users.count_admins() <= 1:
            raise ConflictError("The last administrator cannot delete their account.")
        now = utcnow()
        user.deleted_at = now
        user.is_active = False
        user.email = f"deleted-{user.id}@deleted.invalid"
        user.full_name = ""
        user.password_hash = "!"  # unusable hash
        await self.sessions.revoke_all_for_user(user.id, "account_deleted")
        await self.audit.record(
            AuditAction.USER_DELETED, actor_id=user.id, resource_type="user", resource_id=user.id
        )

    async def dashboard(self, principal: Principal) -> DashboardOut:
        activity = await self.audit_repo.list_for_actor(principal, limit=10)
        docs = DocumentRepository(self.session)
        total, processing = await docs.counts(principal)
        recent, _ = await docs.search(principal, limit=5, offset=0)
        from app.services.chat_service import ChatService
        from app.services.comparison_service import ComparisonService

        convs = await ChatService(self.session).list_for(principal, None, 5, 0)
        comparisons = await ComparisonService(self.session).list_for(principal, 5, 0)
        return DashboardOut(
            total_documents=total,
            documents_processing=processing,
            recent_documents=[
                {
                    "id": str(d.id),
                    "filename": d.filename,
                    "status": d.status,
                    "file_type": d.file_type,
                    "created_at": d.created_at.isoformat(),
                }
                for d in recent
            ],
            recent_conversations=[
                {
                    "id": str(c.id),
                    "title": c.title,
                    "questions": n,
                    "updated_at": c.updated_at.isoformat(),
                }
                for c, n in convs
            ],
            recent_comparisons=[
                {
                    "id": str(c.id),
                    "type": c.comparison_type,
                    "title": f"{c.document_a_name} ↔ {c.document_b_name}",
                    "status": c.status,
                    "differences": (c.stats or {}).get("differences"),
                    "critical": ((c.stats or {}).get("by_severity") or {}).get("critical"),
                    "created_at": c.created_at.isoformat(),
                }
                for c in comparisons
            ],
            recent_activity=activity,  # type: ignore[arg-type]
            quick_actions=[
                QuickAction(key="upload", available=True),
                QuickAction(key="chat", available=True),
                QuickAction(key="compare", available=True),
                QuickAction(key="verify_translation", available=True),
                QuickAction(key="extract", available=True),
            ],
        )

    # ------------------------------------------------------------------ admin
    async def admin_update_user(
        self, admin: Principal, user_id: uuid.UUID, data: AdminUpdateUserRequest
    ) -> User:
        user = await self.users.get_by_id(user_id)
        if user is None:
            raise NotFoundError()
        demoting_or_disabling_admin = user.is_admin and (
            data.role == "user" or data.is_active is False
        )
        if demoting_or_disabling_admin and await self.users.count_admins() <= 1:
            raise ConflictError("At least one active administrator is required.")
        changes = data.model_dump(exclude_none=True)
        for field, value in changes.items():
            setattr(user, field, value)
        if data.is_active is False or data.role is not None:
            await self.sessions.revoke_all_for_user(user.id, "admin_change")
        await self.audit.record(
            AuditAction.ADMIN_USER_UPDATED,
            actor_id=admin.user_id,
            resource_type="user",
            resource_id=user.id,
            metadata=changes,
        )
        return user
