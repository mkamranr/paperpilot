import uuid
from enum import StrEnum
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditLog


class AuditAction(StrEnum):
    USER_REGISTERED = "user.registered"
    USER_LOGIN = "user.login"
    USER_LOGIN_FAILED = "user.login_failed"
    USER_LOCKED = "user.locked"
    USER_LOGOUT = "user.logout"
    USER_EMAIL_VERIFIED = "user.email_verified"
    USER_PASSWORD_RESET_REQUESTED = "user.password_reset_requested"
    USER_PASSWORD_RESET = "user.password_reset"
    USER_PASSWORD_CHANGED = "user.password_changed"
    USER_PROFILE_UPDATED = "user.profile_updated"
    USER_DELETED = "user.deleted"
    SESSION_REVOKED = "session.revoked"
    REFRESH_TOKEN_REUSE = "session.refresh_token_reuse"
    ADMIN_USER_UPDATED = "admin.user_updated"
    ADMIN_CREATED = "admin.created"
    ADMIN_JOB_RETRIED = "admin.job_retried"
    ADMIN_REINDEX = "admin.reindex"
    DOCUMENT_UPLOADED = "document.uploaded"
    DOCUMENT_UPDATED = "document.updated"
    DOCUMENT_DELETED = "document.deleted"
    DOCUMENT_DOWNLOADED = "document.downloaded"
    REPORT_EXPORTED = "report.exported"
    EXTRACTION_CORRECTED = "extraction.corrected"
    MALWARE_DETECTED = "upload.malware_detected"
    QUOTA_UPDATED = "admin.quota_updated"
    SETTINGS_UPDATED = "admin.settings_updated"
    RETENTION_DELETED = "retention.deleted"


class AuditService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record(
        self,
        action: AuditAction,
        *,
        actor_id: uuid.UUID | None,
        resource_type: str | None = None,
        resource_id: uuid.UUID | None = None,
        ip_address: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.session.add(
            AuditLog(
                actor_id=actor_id,
                action=action.value,
                resource_type=resource_type,
                resource_id=resource_id,
                ip_address=ip_address,
                metadata_=metadata or {},
            )
        )
        await self.session.flush()
