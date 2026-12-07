"""Authentication use cases. Routes stay thin; all rules live here."""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import (
    AccountLockedError,
    AuthenticationError,
    ConflictError,
    EmailNotVerifiedError,
    InvalidCredentialsError,
    NotFoundError,
)
from app.core.logging import get_logger
from app.core.principal import Principal
from app.core.security import (
    create_access_token,
    generate_opaque_token,
    hash_password,
    hash_token,
    password_needs_rehash,
    utcnow,
    verify_password,
)
from app.models.auth import OneTimeToken, RefreshToken, TokenPurpose, UserSession
from app.models.user import User, UserRole
from app.repositories.auth import OneTimeTokenRepository, RefreshTokenRepository, SessionRepository
from app.repositories.users import UserRepository
from app.services.audit_service import AuditAction, AuditService
from app.services.email_service import EmailService

log = get_logger(__name__)

# A refresh token presented again within this window (e.g. two browser tabs refreshing at once)
# gets a fresh access token but no new refresh token, instead of being treated as theft.
REFRESH_REUSE_GRACE_SECONDS = 15


@dataclass
class ClientInfo:
    ip_address: str | None = None
    user_agent: str | None = None


@dataclass
class IssuedTokens:
    user: User
    session_id: uuid.UUID
    access_token: str
    expires_in: int
    refresh_token: str | None  # None when an existing refresh cookie remains valid


class AuthService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings | None = None,
        email: EmailService | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.users = UserRepository(session)
        self.sessions = SessionRepository(session)
        self.refresh_tokens = RefreshTokenRepository(session)
        self.one_time = OneTimeTokenRepository(session)
        self.audit = AuditService(session)
        self.email = email or EmailService(self.settings)

    # ------------------------------------------------------------------ registration
    async def register(
        self,
        *,
        email: str,
        password: str,
        full_name: str,
        preferred_language: str,
        client: ClientInfo,
        role: UserRole = UserRole.USER,
    ) -> User:
        if await self.users.get_by_email(email):
            raise ConflictError("An account with this email already exists.", code="email_taken")
        user = User(
            email=email.lower(),
            password_hash=hash_password(password),
            full_name=full_name,
            preferred_language=preferred_language,
            role=role,
        )
        try:
            await self.users.add(user)
        except IntegrityError as exc:  # concurrent registration with the same email
            raise ConflictError(
                "An account with this email already exists.", code="email_taken"
            ) from exc
        await self.audit.record(
            AuditAction.USER_REGISTERED,
            actor_id=user.id,
            resource_type="user",
            resource_id=user.id,
            ip_address=client.ip_address,
        )
        await self._send_verification(user)
        return user

    # ------------------------------------------------------------------ login / sessions
    async def login(self, *, email: str, password: str, client: ClientInfo) -> IssuedTokens:
        user = await self.users.get_by_email(email)
        now = utcnow()

        if user is not None and user.locked_until and user.locked_until > now:
            raise AccountLockedError()

        # Always run the hash check (against a dummy hash for unknown emails) to equalise timing.
        password_ok = verify_password(password, user.password_hash if user else None)
        if user is None or not password_ok:
            if user is not None:
                await self._register_failed_login(user, client)
            # Persist the failure counter even though the request fails.
            await self.session.commit()
            raise InvalidCredentialsError()

        if not user.is_active:
            raise InvalidCredentialsError()  # same message: don't reveal disabled accounts
        if self.settings.require_email_verification and not user.email_verified:
            raise EmailNotVerifiedError()

        if password_needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now

        user_session = UserSession(
            user_id=user.id,
            ip_address=client.ip_address,
            user_agent=(client.user_agent or "")[:512] or None,
            expires_at=now + timedelta(days=self.settings.refresh_token_ttl_days),
        )
        await self.sessions.add(user_session)
        raw_refresh = await self._issue_refresh_token(user_session)
        await self.audit.record(
            AuditAction.USER_LOGIN,
            actor_id=user.id,
            resource_type="session",
            resource_id=user_session.id,
            ip_address=client.ip_address,
        )
        access, ttl = create_access_token(user.id, user_session.id, user.role)
        return IssuedTokens(user, user_session.id, access, ttl, raw_refresh)

    async def _register_failed_login(self, user: User, client: ClientInfo) -> None:
        user.failed_login_count += 1
        await self.audit.record(
            AuditAction.USER_LOGIN_FAILED,
            actor_id=user.id,
            resource_type="user",
            resource_id=user.id,
            ip_address=client.ip_address,
        )
        if user.failed_login_count >= self.settings.login_max_failures:
            user.locked_until = utcnow() + timedelta(minutes=self.settings.login_lockout_minutes)
            user.failed_login_count = 0
            await self.audit.record(
                AuditAction.USER_LOCKED,
                actor_id=user.id,
                resource_type="user",
                resource_id=user.id,
                ip_address=client.ip_address,
            )

    async def _issue_refresh_token(self, user_session: UserSession) -> str:
        raw = generate_opaque_token()
        await self.refresh_tokens.add(
            RefreshToken(
                session_id=user_session.id,
                token_hash=hash_token(raw),
                expires_at=user_session.expires_at,
            )
        )
        return raw

    async def refresh(self, raw_refresh: str | None) -> IssuedTokens:
        if not raw_refresh:
            raise AuthenticationError()
        token = await self.refresh_tokens.get_by_hash_for_update(hash_token(raw_refresh))
        if token is None:
            raise AuthenticationError()
        now = utcnow()
        user_session = await self.sessions.get_active(token.session_id)
        if user_session is None or token.expires_at <= now:
            raise AuthenticationError("Session expired. Please sign in again.")
        user = await self.users.get_by_id(user_session.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError()

        if token.used_at is not None:
            if (now - token.used_at).total_seconds() <= REFRESH_REUSE_GRACE_SECONDS:
                access, ttl = create_access_token(user.id, user_session.id, user.role)
                return IssuedTokens(user, user_session.id, access, ttl, None)
            # Reuse of a rotated token: assume it was stolen and end the session.
            await self.sessions.revoke(user_session.id, "refresh_token_reuse")
            await self.audit.record(
                AuditAction.REFRESH_TOKEN_REUSE,
                actor_id=user.id,
                resource_type="session",
                resource_id=user_session.id,
            )
            await self.session.commit()
            raise AuthenticationError("Session expired. Please sign in again.")

        token.used_at = now
        user_session.last_used_at = now
        new_raw = await self._issue_refresh_token(user_session)
        access, ttl = create_access_token(user.id, user_session.id, user.role)
        return IssuedTokens(user, user_session.id, access, ttl, new_raw)

    async def logout(self, raw_refresh: str | None, client: ClientInfo) -> None:
        if not raw_refresh:
            return
        token = await self.refresh_tokens.get_by_hash_for_update(hash_token(raw_refresh))
        if token is None:
            return
        user_session = await self.sessions.get(token.session_id)
        await self.sessions.revoke(token.session_id, "logout")
        await self.audit.record(
            AuditAction.USER_LOGOUT,
            actor_id=user_session.user_id if user_session else None,
            resource_type="session",
            resource_id=token.session_id,
            ip_address=client.ip_address,
        )

    async def list_sessions(self, principal: Principal) -> list[UserSession]:
        return await self.sessions.list_active_for_user(principal.user_id)

    async def revoke_session(self, principal: Principal, session_id: uuid.UUID) -> None:
        target = await self.sessions.get_active(session_id)
        if target is None or target.user_id != principal.user_id:
            raise NotFoundError()
        await self.sessions.revoke(session_id, "user_revoked")
        await self.audit.record(
            AuditAction.SESSION_REVOKED,
            actor_id=principal.user_id,
            resource_type="session",
            resource_id=session_id,
        )

    # ------------------------------------------------------------------ email verification
    async def _create_one_time_token(
        self, user: User, purpose: TokenPurpose, ttl: timedelta
    ) -> str:
        now = utcnow()
        await self.one_time.invalidate_for_user(user.id, purpose, now)
        raw = generate_opaque_token()
        await self.one_time.add(
            OneTimeToken(
                user_id=user.id, purpose=purpose, token_hash=hash_token(raw), expires_at=now + ttl
            )
        )
        return raw

    async def _send_verification(self, user: User) -> None:
        if user.email_verified or not self.email.enabled:
            return
        raw = await self._create_one_time_token(
            user,
            TokenPurpose.EMAIL_VERIFICATION,
            timedelta(hours=self.settings.email_token_ttl_hours),
        )
        await self.email.send_verification(user.email, raw)

    async def resend_verification(self, email: str) -> None:
        user = await self.users.get_by_email(email)
        if user is not None and user.is_active:
            await self._send_verification(user)

    async def verify_email(self, raw: str) -> None:
        token = await self.one_time.get_valid_for_update(
            hash_token(raw), TokenPurpose.EMAIL_VERIFICATION
        )
        if token is None:
            raise AuthenticationError("This verification link is invalid or has expired.")
        user = await self.users.get_by_id(token.user_id)
        if user is None:
            raise AuthenticationError("This verification link is invalid or has expired.")
        token.used_at = utcnow()
        user.email_verified = True
        await self.audit.record(
            AuditAction.USER_EMAIL_VERIFIED,
            actor_id=user.id,
            resource_type="user",
            resource_id=user.id,
        )

    # ------------------------------------------------------------------ passwords
    async def forgot_password(self, email: str, client: ClientInfo) -> None:
        """Always succeeds from the caller's view, so account existence is not revealed."""
        user = await self.users.get_by_email(email)
        if user is None or not user.is_active:
            return
        raw = await self._create_one_time_token(
            user,
            TokenPurpose.PASSWORD_RESET,
            timedelta(minutes=self.settings.reset_token_ttl_minutes),
        )
        await self.audit.record(
            AuditAction.USER_PASSWORD_RESET_REQUESTED,
            actor_id=user.id,
            resource_type="user",
            resource_id=user.id,
            ip_address=client.ip_address,
        )
        await self.email.send_password_reset(user.email, raw)

    async def reset_password(self, raw: str, new_password: str, client: ClientInfo) -> None:
        token = await self.one_time.get_valid_for_update(
            hash_token(raw), TokenPurpose.PASSWORD_RESET
        )
        if token is None:
            raise AuthenticationError("This reset link is invalid or has expired.")
        user = await self.users.get_by_id(token.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("This reset link is invalid or has expired.")
        token.used_at = utcnow()
        user.password_hash = hash_password(new_password)
        user.failed_login_count = 0
        user.locked_until = None
        # Possession of the reset link proves control of the mailbox.
        user.email_verified = True
        await self.sessions.revoke_all_for_user(user.id, "password_reset")
        await self.audit.record(
            AuditAction.USER_PASSWORD_RESET,
            actor_id=user.id,
            resource_type="user",
            resource_id=user.id,
            ip_address=client.ip_address,
        )

    async def change_password(
        self, principal: Principal, current_password: str, new_password: str
    ) -> None:
        user = await self.users.get_by_id(principal.user_id)
        if user is None or not verify_password(current_password, user.password_hash):
            raise InvalidCredentialsError("Current password is incorrect.")
        user.password_hash = hash_password(new_password)
        await self.sessions.revoke_all_for_user(
            user.id, "password_changed", except_session=principal.session_id
        )
        await self.audit.record(
            AuditAction.USER_PASSWORD_CHANGED,
            actor_id=user.id,
            resource_type="user",
            resource_id=user.id,
        )
