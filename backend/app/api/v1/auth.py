import uuid

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    CSRF_COOKIE,
    REFRESH_COOKIE,
    CurrentPrincipal,
    DbSession,
    client_info,
    verify_csrf,
)
from app.core import rate_limit
from app.core.config import get_settings
from app.core.security import generate_csrf_token
from app.schemas.auth import (
    AuthResponse,
    ChangePasswordRequest,
    EmailRequest,
    LoginRequest,
    MessageResponse,
    RegisterRequest,
    ResetPasswordRequest,
    SessionOut,
    TokenRequest,
    TokenResponse,
    UserOut,
)
from app.services.auth_service import AuthService, IssuedTokens
from app.services.user_service import UserService

router = APIRouter(prefix="/auth", tags=["auth"])

_REFRESH_PATH = "/api/v1/auth"


async def _limit(request: Request, scope: str, extra: str = "") -> None:
    ip = request.client.host if request.client else "unknown"
    limit = get_settings().rate_limit_auth_per_minute
    await rate_limit.enforce(f"{scope}:{ip}", limit)
    if extra:
        await rate_limit.enforce(f"{scope}:acct:{extra}", limit)


def _set_auth_cookies(response: Response, tokens: IssuedTokens) -> None:
    settings = get_settings()
    if tokens.refresh_token is not None:
        response.set_cookie(
            REFRESH_COOKIE,
            tokens.refresh_token,
            max_age=settings.refresh_token_ttl_days * 86400,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="strict",
            path=_REFRESH_PATH,
        )
        response.set_cookie(
            CSRF_COOKIE,
            generate_csrf_token(),
            max_age=settings.refresh_token_ttl_days * 86400,
            httponly=False,  # readable by the SPA for the double-submit header
            secure=settings.cookie_secure,
            samesite="strict",
            path="/",
        )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path=_REFRESH_PATH)
    response.delete_cookie(CSRF_COOKIE, path="/")


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, request: Request, db: DbSession) -> UserOut:
    await _limit(request, "register")
    user = await AuthService(db).register(
        email=body.email,
        password=body.password,
        full_name=body.full_name,
        preferred_language=body.preferred_language,
        client=client_info(request),
    )
    return UserOut.model_validate(user)


@router.post("/login", response_model=AuthResponse)
async def login(
    body: LoginRequest, request: Request, response: Response, db: DbSession
) -> AuthResponse:
    await _limit(request, "login", body.email)
    tokens = await AuthService(db).login(
        email=body.email, password=body.password, client=client_info(request)
    )
    _set_auth_cookies(response, tokens)
    return AuthResponse(
        access_token=tokens.access_token,
        expires_in=tokens.expires_in,
        user=UserOut.model_validate(tokens.user),
    )


@router.post("/refresh", response_model=AuthResponse, dependencies=[Depends(verify_csrf)])
async def refresh(request: Request, response: Response, db: DbSession) -> AuthResponse:
    await _limit(request, "refresh")
    tokens = await AuthService(db).refresh(request.cookies.get(REFRESH_COOKIE))
    _set_auth_cookies(response, tokens)
    return AuthResponse(
        access_token=tokens.access_token,
        expires_in=tokens.expires_in,
        user=UserOut.model_validate(tokens.user),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(verify_csrf)])
async def logout(request: Request, response: Response, db: DbSession) -> Response:
    await AuthService(db).logout(request.cookies.get(REFRESH_COOKIE), client_info(request))
    response.status_code = status.HTTP_204_NO_CONTENT
    _clear_auth_cookies(response)
    return response


@router.post("/forgot-password", response_model=MessageResponse)
async def forgot_password(body: EmailRequest, request: Request, db: DbSession) -> MessageResponse:
    await _limit(request, "forgot", body.email)
    await AuthService(db).forgot_password(body.email, client_info(request))
    return MessageResponse(
        message="If an account exists for that email, a reset link has been sent."
    )


@router.post("/reset-password", response_model=MessageResponse)
async def reset_password(
    body: ResetPasswordRequest, request: Request, db: DbSession
) -> MessageResponse:
    await _limit(request, "reset")
    await AuthService(db).reset_password(body.token, body.new_password, client_info(request))
    return MessageResponse(message="Your password has been reset. Please sign in.")


@router.post("/verify-email", response_model=MessageResponse)
async def verify_email(body: TokenRequest, request: Request, db: DbSession) -> MessageResponse:
    await _limit(request, "verify")
    await AuthService(db).verify_email(body.token)
    return MessageResponse(message="Email verified.")


@router.post("/resend-verification", response_model=MessageResponse)
async def resend_verification(
    body: EmailRequest, request: Request, db: DbSession
) -> MessageResponse:
    await _limit(request, "resend", body.email)
    await AuthService(db).resend_verification(body.email)
    return MessageResponse(message="If the account needs verification, an email has been sent.")


@router.get("/me", response_model=UserOut)
async def me(principal: CurrentPrincipal, db: DbSession) -> UserOut:
    return UserOut.model_validate(await UserService(db).get_current(principal))


@router.post("/change-password", response_model=MessageResponse)
async def change_password(
    body: ChangePasswordRequest, request: Request, principal: CurrentPrincipal, db: DbSession
) -> MessageResponse:
    await _limit(request, "change-password", str(principal.user_id))
    await AuthService(db).change_password(principal, body.current_password, body.new_password)
    return MessageResponse(message="Password changed. Other sessions were signed out.")


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(principal: CurrentPrincipal, db: DbSession) -> list[SessionOut]:
    sessions = await AuthService(db).list_sessions(principal)
    return [
        SessionOut.model_validate(s).model_copy(update={"current": s.id == principal.session_id})
        for s in sessions
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> Response:
    await AuthService(db).revoke_session(principal, session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router", "TokenResponse"]
