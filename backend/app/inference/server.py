"""Internal inference service: hosts the embedding model once for the API and all workers
(and the reranker in Milestone 4). Not exposed outside the Docker network.

    uvicorn app.inference.server:app --host 0.0.0.0 --port 8100

The model loads at start-up from EMBEDDING_MODEL_PATH (offline). If it can't load, /health
reports it and /embed returns 503, so callers retry instead of indexing with nothing.
"""

import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from app.ai.providers.embeddings import (
    BGEM3LocalProvider,
    EmbeddingProvider,
    EmbeddingUnavailableError,
    HashingEmbeddingProvider,
)
from app.ai.providers.reranker import LexicalReranker, LocalReranker, RerankerProvider
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger

log = get_logger(__name__)
_state: dict[str, EmbeddingProvider | RerankerProvider | str | None] = {
    "embedder": None,
    "error": None,
    "reranker": None,
    "reranker_error": None,
}


def _load() -> None:
    s = get_settings()
    try:
        if s.embedding_provider == "hashing":  # CI/dev only
            _state["embedder"] = HashingEmbeddingProvider(s.embedding_dimension)
        else:
            _state["embedder"] = BGEM3LocalProvider(
                s.model_path(s.embedding_model_path, "bge-m3"),
                s.embedding_model,
                s.embedding_device,
                s.embedding_batch_size,
                s.embedding_max_length,
            )
        log.info("embedding_model_loaded", model=s.embedding_model)
    except Exception as exc:  # noqa: BLE001 - reported on /health
        _state["error"] = type(exc).__name__ + ": " + str(exc)[:300]
        log.error("embedding_model_failed", error=_state["error"])
    if not s.reranker_enabled:
        return
    try:
        if s.reranker_provider == "lexical":  # CI/dev only
            _state["reranker"] = LexicalReranker()
        else:
            _state["reranker"] = LocalReranker(
                s.model_path(s.reranker_model_path, "bge-reranker-v2-m3"),
                s.reranker_model,
                s.embedding_device,
            )
        log.info("reranker_loaded", model=s.reranker_model)
    except Exception as exc:  # noqa: BLE001
        _state["reranker_error"] = type(exc).__name__ + ": " + str(exc)[:300]
        log.error("reranker_failed", error=_state["reranker_error"])


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging(get_settings().app_debug)
    _load()
    yield


app = FastAPI(title="PaperPilot inference", lifespan=lifespan, docs_url=None, redoc_url=None)


def _auth(authorization: str | None = Header(default=None)) -> None:
    key = get_settings().inference_api_key
    if key is None:
        return
    expected = f"Bearer {key.get_secret_value()}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401)


class EmbedRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=256)
    kind: Literal["document", "query"] = "document"


@app.get("/health")
async def health() -> dict:
    s = get_settings()
    return {
        "embedding_loaded": _state["embedder"] is not None,
        "embedding_model": s.embedding_model,
        "error": _state["error"],
        "reranker_loaded": _state["reranker"] is not None,
        "reranker_model": s.reranker_model if s.reranker_enabled else None,
        "reranker_error": _state["reranker_error"],
    }


class RerankRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    passages: list[str] = Field(min_length=1, max_length=100)


@app.post("/rerank", dependencies=[Depends(_auth)])
async def rerank(body: RerankRequest) -> dict:
    reranker = _state["reranker"]
    if not isinstance(reranker, (LocalReranker, LexicalReranker)):
        raise HTTPException(status_code=503, detail="Reranker not loaded")
    scores = await reranker.rerank(body.query, body.passages)
    name = get_settings().reranker_model if isinstance(reranker, LocalReranker) else reranker.name
    return {"model": name, "scores": scores}


@app.post("/embed", dependencies=[Depends(_auth)])
async def embed(body: EmbedRequest) -> dict:
    embedder = _state["embedder"]
    if not isinstance(embedder, (BGEM3LocalProvider, HashingEmbeddingProvider)):
        raise HTTPException(status_code=503, detail="Embedding model not loaded")
    try:
        if body.kind == "query":
            items = [await embedder.embed_query(t) for t in body.texts]
        else:
            items = await embedder.embed_documents(body.texts)
    except EmbeddingUnavailableError as exc:
        raise HTTPException(status_code=503) from exc
    s = get_settings()
    return {
        "model": embedder.name
        if isinstance(embedder, HashingEmbeddingProvider)
        else s.embedding_model,
        "dimension": embedder.dimension,
        "items": [
            {"dense": e.dense, "sparse": {"indices": e.sparse.indices, "values": e.sparse.values}}
            for e in items
        ],
    }
