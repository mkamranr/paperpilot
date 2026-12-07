"""Embedding providers (EMBEDDING_PROVIDER).

Every provider returns, per text, a dense vector and a sparse lexical vector, so hybrid search
(semantic + keyword) works the same whichever runs:

- local:   BGE-M3 loaded in-process with FlagEmbedding (dense + learned lexical weights). Used by
           the inference service. Weights come from EMBEDDING_MODEL_PATH; never downloaded.
- remote:  HTTP client for the inference service, so the API and every worker share one copy of
           the model instead of each loading ~2.3 GB.
- hashing: deterministic, model-free feature hashing. Lexical only. For tests/CI; refused in
           production by settings validation.
"""

import asyncio
import hashlib
import math
import os
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.document_processing.normalization.text import normalize_for_matching

log = get_logger(__name__)


class EmbeddingUnavailableError(Exception):
    """The embedding backend is unreachable or not loaded. Transient for workers."""


@dataclass
class SparseVector:
    indices: list[int]
    values: list[float]


@dataclass
class Embedding:
    dense: list[float]
    sparse: SparseVector


class EmbeddingProvider(Protocol):
    name: str  # model identifier stored with every vector
    dimension: int

    async def embed_documents(self, texts: Sequence[str]) -> list[Embedding]: ...

    async def embed_query(self, text: str) -> Embedding: ...

    def count_tokens(self, text: str) -> int | None: ...

    async def health(self) -> bool: ...


# --------------------------------------------------------------------------- hashing
_WORD = re.compile(r"\w+", re.UNICODE)


def _h(token: str, buckets: int) -> int:
    return int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8).digest(), "big") % buckets


class HashingEmbeddingProvider:
    def __init__(self, dimension: int) -> None:
        self.dimension = dimension
        self.name = f"hashing-{dimension}"

    def _one(self, text: str) -> Embedding:
        words = _WORD.findall(normalize_for_matching(text))
        counts = Counter(words)
        sparse: dict[int, float] = {}
        for w, c in counts.items():
            idx = _h(w, 2**24)
            sparse[idx] = sparse.get(idx, 0.0) + 1.0 + math.log(c)
        dense = [0.0] * self.dimension
        features = list(words) + [w[i : i + 3] for w in words for i in range(max(1, len(w) - 2))]
        for f in features:
            hv = _h(f, 2**32)
            dense[hv % self.dimension] += 1.0 if (hv >> 20) & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in dense)) or 1.0
        return Embedding(
            [v / norm for v in dense],
            SparseVector(list(sparse), [round(v, 4) for v in sparse.values()]),
        )

    async def embed_documents(self, texts: Sequence[str]) -> list[Embedding]:
        return [self._one(t) for t in texts]

    async def embed_query(self, text: str) -> Embedding:
        return self._one(text)

    def count_tokens(self, text: str) -> int | None:
        return None

    async def health(self) -> bool:
        return True


# --------------------------------------------------------------------------- local BGE-M3
class BGEM3LocalProvider:
    def __init__(
        self, model_path: str, model_name: str, device: str, batch_size: int, max_length: int
    ) -> None:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        if not os.path.isdir(model_path):
            raise EmbeddingUnavailableError(f"Embedding model not found at {model_path}")
        from FlagEmbedding import BGEM3FlagModel

        self.model: Any = BGEM3FlagModel(model_path, use_fp16=device != "cpu", devices=device)
        self.name = model_name
        self.dimension = 1024
        self.batch_size = batch_size
        self.max_length = max_length
        self._lock = asyncio.Lock()  # one encode at a time per process; torch uses all cores

    def _encode(self, texts: list[str], max_length: int) -> list[Embedding]:
        out = self.model.encode(
            texts,
            batch_size=self.batch_size,
            max_length=max_length,
            return_dense=True,
            return_sparse=True,
            return_colbert_vecs=False,
        )
        result = []
        for dense, lexical in zip(out["dense_vecs"], out["lexical_weights"], strict=True):
            items = sorted((int(k), float(v)) for k, v in lexical.items() if float(v) > 0)
            result.append(
                Embedding(
                    [float(x) for x in dense],
                    SparseVector([k for k, _ in items], [round(v, 5) for _, v in items]),
                )
            )
        return result

    async def embed_documents(self, texts: Sequence[str]) -> list[Embedding]:
        async with self._lock:
            return await asyncio.to_thread(self._encode, list(texts), self.max_length)

    async def embed_query(self, text: str) -> Embedding:
        async with self._lock:
            return (await asyncio.to_thread(self._encode, [text], 512))[0]

    def count_tokens(self, text: str) -> int | None:
        return len(self.model.tokenizer(text, add_special_tokens=False)["input_ids"])

    async def health(self) -> bool:
        return True


# --------------------------------------------------------------------------- remote
class RemoteEmbeddingProvider:
    def __init__(
        self,
        base_url: str,
        model_name: str,
        dimension: int,
        timeout: int,
        api_key: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.name = model_name
        self.dimension = dimension
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx.AsyncClient(timeout=timeout, headers=headers)

    async def _post(self, texts: list[str], kind: str) -> list[Embedding]:
        try:
            r = await self.client.post(
                f"{self.base_url}/embed", json={"texts": texts, "kind": kind}
            )
            r.raise_for_status()
        except httpx.HTTPError as exc:
            raise EmbeddingUnavailableError("Embedding service unavailable") from exc
        body = r.json()
        if body.get("model") != self.name or body.get("dimension") != self.dimension:
            raise EmbeddingUnavailableError(
                f"Inference service runs {body.get('model')} ({body.get('dimension')}d) but "
                f"EMBEDDING_MODEL={self.name} ({self.dimension}d)"
            )
        return [
            Embedding(i["dense"], SparseVector(i["sparse"]["indices"], i["sparse"]["values"]))
            for i in body["items"]
        ]

    async def embed_documents(self, texts: Sequence[str]) -> list[Embedding]:
        return await self._post(list(texts), "document")

    async def embed_query(self, text: str) -> Embedding:
        return (await self._post([text], "query"))[0]

    def count_tokens(self, text: str) -> int | None:
        return None  # the chunker's estimate is used; the service truncates at max_length

    async def health(self) -> bool:
        try:
            r = await self.client.get(f"{self.base_url}/health", timeout=3)
            return r.status_code == 200 and r.json().get("embedding_loaded") is True
        except httpx.HTTPError:
            return False


# --------------------------------------------------------------------------- factory
_override: EmbeddingProvider | None = None


@lru_cache(maxsize=1)
def _build() -> EmbeddingProvider:
    s = get_settings()
    if s.embedding_provider == "hashing":
        return HashingEmbeddingProvider(s.embedding_dimension)
    if s.embedding_provider == "local":
        return BGEM3LocalProvider(
            s.model_path(s.embedding_model_path, "bge-m3"),
            s.embedding_model,
            s.embedding_device,
            s.embedding_batch_size,
            s.embedding_max_length,
        )
    key = s.inference_api_key.get_secret_value() if s.inference_api_key else None
    return RemoteEmbeddingProvider(
        s.inference_url, s.embedding_model, s.embedding_dimension, s.inference_timeout_seconds, key
    )


def get_embedding_provider() -> EmbeddingProvider:
    return _override or _build()


async def reset_async_clients() -> None:
    """Close loop-bound HTTP clients (remote embeddings, Qdrant). Called after each worker task
    because Celery tasks run on a fresh event loop each time."""
    from app.ai.providers.reranker import reset_reranker_client
    from app.ai.rag import vector_index

    await reset_reranker_client()
    if _build.cache_info().currsize and isinstance(_build(), RemoteEmbeddingProvider):
        await _build().client.aclose()  # type: ignore[union-attr]
        _build.cache_clear()
    index = vector_index._index
    if index is not None:
        try:
            await index.client.close()
        finally:
            vector_index.set_vector_index(None)


def set_embedding_provider(p: EmbeddingProvider | None) -> None:
    global _override
    _override = p
