from fastapi import APIRouter, Request, Response, status

from app.api.deps import CSRF_COOKIE, REFRESH_COOKIE, CurrentPrincipal, DbSession
from app.schemas.auth import UserOut
from app.schemas.user import DashboardOut, DeleteAccountRequest, UpdateProfileRequest
from app.services.document_service import DocumentService
from app.services.user_service import UserService

router = APIRouter(tags=["workspace"])


@router.patch("/users/me", response_model=UserOut)
async def update_profile(
    body: UpdateProfileRequest, principal: CurrentPrincipal, db: DbSession
) -> UserOut:
    return UserOut.model_validate(await UserService(db).update_profile(principal, body))


@router.post("/users/me/delete", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    body: DeleteAccountRequest, request: Request, principal: CurrentPrincipal, db: DbSession
) -> Response:
    """POST (not DELETE) because it carries the password confirmation in the body."""
    await UserService(db).delete_account(principal, body.password)
    documents = DocumentService(db)
    await documents.delete_all_for_owner(principal.user_id)
    await db.commit()
    documents.dispatch_pending()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return response


@router.get("/workspace/dashboard", response_model=DashboardOut)
async def dashboard(principal: CurrentPrincipal, db: DbSession) -> DashboardOut:
    return await UserService(db).dashboard(principal)


@router.get("/users/me/usage")
async def my_usage(principal: CurrentPrincipal, db: DbSession) -> dict:
    """Quota meters and the workspace retention policy, shown in Settings and Documents."""
    from app.services.quota_service import QuotaService
    from app.services.retention_service import get_retention

    return {
        "quotas": await QuotaService(db).status(principal.user_id),
        "retention_days": (await get_retention(db))["document_days"],
    }
