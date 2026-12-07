"""Rerankers (spec §6.3 RerankerProvider). Scores (query, passage) pairs in 0..1.

- local:   BGE reranker v2 m3 in-process (FlagEmbedding); used by the inference service.
- remote:  the inference service (default for API/workers).
- lexical: model-free token-overlap scorer for tests; refused in production.
"""

import asyncio
import os
import re
from collections.abc import Sequence
from functools import lru_cache
from typing import Any, Protocol

import httpx

from app.core.config import get_settings
from app.document_processing.normalization.text import normalize_for_matching


class RerankerUnavailableError(Exception):
    pass


class RerankerProvider(Protocol):
    name: str

    async def rerank(self, query: str, passages: Sequence[str]) -> list[float]: ...

    async def health(self) -> bool: ...


_WORD = re.compile(r"\w+", re.UNICODE)
_STOP = {
    "the",
    "and",
    "what",
    "which",
    "who",
    "how",
    "when",
    "where",
    "why",
    "does",
    "this",
    "that",
    "with",
    "for",
    "are",
    "was",
    "from",
    "about",
    "there",
    "have",
    "has",
    "any",
    "can",
    "you",
    "ما",
    "ماذا",
    "هل",
    "في",
    "من",
    "على",
    "الى",
    "إلى",
    "عن",
    "هذا",
    "هذه",
    "التي",
    "الذي",
    "كم",
}


class LexicalReranker:
    name = "lexical"

    async def rerank(self, query: str, passages: Sequence[str]) -> list[float]:
        q = {
            w for w in _WORD.findall(normalize_for_matching(query)) if len(w) > 2 and w not in _STOP
        }
        scores = []
        for p in passages:
            words = set(_WORD.findall(normalize_for_matching(p)))
            scores.append(round(len(q & words) / len(q), 4) if q else 0.0)
        return scores

    async def health(self) -> bool:
        return True


class LocalReranker:
    def __init__(self, path: str, name: str, device: str) -> None:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        if not os.path.isdir(path):
            raise RerankerUnavailableError(f"Reranker model not found at {path}")
        from FlagEmbedding import FlagReranker

        self.model: Any = FlagReranker(path, use_fp16=device != "cpu", devices=device)
        self.name = name
        self._lock = asyncio.Lock()

    async def rerank(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        pairs = [[query, p] for p in passages]
        async with self._lock:
            scores = await asyncio.to_thread(
                self.model.compute_score, pairs, normalize=True, max_length=1024
            )
        if isinstance(scores, float):
            scores = [scores]
        return [round(float(s), 5) for s in scores]

    async def health(self) -> bool:
        return True


class RemoteReranker:
    def __init__(self, base_url: str, name: str, timeout: int, api_key: str | None) -> None:
        self.base_url = base_url.rstrip("/")
        self.name = name
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx.AsyncClient(timeout=timeout, headers=headers)

    async def rerank(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        try:
            r = await self.client.post(
                f"{self.base_url}/rerank", json={"query": query, "passages": list(passages)}
            )
            r.raise_for_status()
        except httpx.HTTPError as exc:
            raise RerankerUnavailableError("Reranker unavailable") from exc
        body = r.json()
        if body.get("model") != self.name:
            raise RerankerUnavailableError(f"Inference service runs reranker {body.get('model')}")
        return [float(s) for s in body["scores"]]

    async def health(self) -> bool:
        try:
            r = await self.client.get(f"{self.base_url}/health", timeout=3)
            return r.status_code == 200 and r.json().get("reranker_loaded") is True
        except httpx.HTTPError:
            return False


_override: RerankerProvider | None = None


@lru_cache(maxsize=1)
def _build() -> RerankerProvider:
    s = get_settings()
    if s.reranker_provider == "lexical":
        return LexicalReranker()
    if s.reranker_provider == "local":
        return LocalReranker(
            s.model_path(s.reranker_model_path, "bge-reranker-v2-m3"),
            s.reranker_model,
            s.embedding_device,
        )
    key = s.inference_api_key.get_secret_value() if s.inference_api_key else None
    return RemoteReranker(s.inference_url, s.reranker_model, s.inference_timeout_seconds, key)


def get_reranker() -> RerankerProvider:
    return _override or _build()


def set_reranker(p: RerankerProvider | None) -> None:
    global _override
    _override = p


async def reset_reranker_client() -> None:
    if _build.cache_info().currsize:
        provider = _build()
        if isinstance(provider, RemoteReranker):
            await provider.client.aclose()
        _build.cache_clear()
