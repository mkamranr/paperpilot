import asyncio

import httpx
from fastapi import APIRouter, Response, status
from redis import asyncio as aioredis
from sqlalchemy import text

from app.api.deps import AdminPrincipal
from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.storage import get_storage

router = APIRouter(prefix="/health", tags=["system"])


async def _check_db() -> bool:
    try:
        async with get_sessionmaker()() as s:
            await s.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001 - health check reports, never raises
        return False


async def _check_redis() -> bool:
    url = get_settings().redis_url
    if url.startswith("memory://"):
        return True
    client = aioredis.from_url(url, socket_timeout=1, socket_connect_timeout=1)
    try:
        return bool(await client.ping())
    except Exception:  # noqa: BLE001
        return False
    finally:
        await client.aclose()


async def _check_http(url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=2) as client:
            r = await client.get(url)
        return r.status_code < 500
    except httpx.HTTPError:
        return False


@router.get("/live")
async def live() -> dict:
    """Liveness: the process is up. Used by Docker to restart a hung container."""
    return {"status": "ok"}


@router.get("")
async def health(response: Response) -> dict:
    """Readiness: core dependencies reachable."""
    from app.ai.rag.vector_index import get_vector_index

    db, redis, qdrant, storage = await asyncio.gather(
        _check_db(), _check_redis(), _safe(get_vector_index().health()), get_storage().health()
    )
    checks = {"database": db, "redis": redis, "storage": storage, "vector_index": qdrant}
    ok = db and redis and storage and qdrant
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if ok else "degraded", "checks": checks}


@router.get("/ai")
async def health_ai(_: AdminPrincipal) -> dict:
    """What AI/processing components are configured and reachable. Admins only: it reveals
    model names and internal configuration. Also served as /admin/models."""
    from app.ai.providers.embeddings import get_embedding_provider
    from app.ai.providers.llm import get_llm
    from app.ai.providers.reranker import get_reranker
    from app.ai.rag.vector_index import get_vector_index
    from app.document_processing import parsers
    from app.document_processing.ocr import engines

    s = get_settings()
    llm, embed_ok, index_ok, rerank_ok = await asyncio.gather(
        _safe(get_llm().health()),
        _safe(get_embedding_provider().health()),
        _safe(get_vector_index().health()),
        _safe(get_reranker().health()) if s.reranker_enabled else _false(),
    )
    return {
        "llm": {"provider": s.ai_provider, "model": get_llm().name, "reachable": llm},
        "reranker": {"enabled": s.reranker_enabled, "model": s.reranker_model, "ready": rerank_ok},
        "citation_mode": s.citation_mode,
        "embeddings": {
            "provider": s.embedding_provider,
            "model": get_embedding_provider().name,
            "dimension": s.embedding_dimension,
            "ready": embed_ok,
        },
        "vector_index": {"collection": s.qdrant_collection, "reachable": index_ok},
        "parser": parsers.status(),
        "ocr": await asyncio.to_thread(engines.status),
        "external_ai_enabled": s.enable_external_ai,
    }


async def _false() -> bool:
    return False


async def _safe(coro) -> bool:  # type: ignore[no-untyped-def]
    try:
        return bool(await coro)
    except Exception:  # noqa: BLE001
        return False
