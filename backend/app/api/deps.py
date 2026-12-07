from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AuthenticationError, PermissionDeniedError
from app.core.principal import Principal
from app.core.security import decode_access_token
from app.db.session import get_db
from app.repositories.auth import SessionRepository
from app.repositories.users import UserRepository
from app.services.auth_service import ClientInfo

DbSession = Annotated[AsyncSession, Depends(get_db)]

_bearer = HTTPBearer(auto_error=False)

REFRESH_COOKIE = "pp_refresh"
CSRF_COOKIE = "pp_csrf"
CSRF_HEADER = "X-CSRF-Token"


def client_info(request: Request) -> ClientInfo:
    return ClientInfo(
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )


async def get_principal(
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """Validates the access token AND that its session is still live, so logout, password
    changes and admin deactivation take effect immediately rather than at token expiry."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError()
    claims = decode_access_token(credentials.credentials)
    session = await SessionRepository(db).get_active(claims.session_id)
    if session is None or session.user_id != claims.user_id:
        raise AuthenticationError("Session expired. Please sign in again.")
    user = await UserRepository(db).get_by_id(claims.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError()
    # Role is read from the database, not the token, so demotions apply immediately.
    return Principal(user_id=user.id, session_id=session.id, role=user.role)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


async def require_admin(principal: CurrentPrincipal) -> Principal:
    if not principal.is_admin:
        raise PermissionDeniedError()
    return principal


AdminPrincipal = Annotated[Principal, Depends(require_admin)]


def verify_csrf(request: Request) -> None:
    """Double-submit check for endpoints authenticated by the refresh cookie."""
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    if not cookie or not header or cookie != header:
        raise PermissionDeniedError("Missing or invalid CSRF token.", code="csrf_failed")


async def limit_exports(principal: CurrentPrincipal) -> None:
    """Per-user rate limit on report/data downloads (rendering PDFs is CPU-heavy)."""
    from app.core import rate_limit
    from app.core.config import get_settings

    await rate_limit.enforce(
        f"export:{principal.user_id}", get_settings().rate_limit_export_per_minute
    )
