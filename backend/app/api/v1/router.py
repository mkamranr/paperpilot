from fastapi import APIRouter

from app.api.v1 import (
    admin,
    auth,
    comparisons,
    conversations,
    documents,
    extractions,
    health,
    reports,
    search,
    translations,
    users,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(documents.router)
api_router.include_router(search.router)
api_router.include_router(conversations.router)
api_router.include_router(comparisons.router)
api_router.include_router(translations.router)
api_router.include_router(extractions.router)
api_router.include_router(reports.router)
api_router.include_router(admin.router)
