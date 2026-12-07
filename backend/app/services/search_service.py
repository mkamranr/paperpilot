"""Search over a user's documents (spec §4.9): hybrid (semantic + keyword, fused with RRF),
semantic-only or keyword-only. Results carry page references and a snippet.

Authorisation is enforced twice: the vector query is filtered by owner, and every hit is
re-checked against PostgreSQL before it is returned.
"""

import re
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers.embeddings import EmbeddingUnavailableError, get_embedding_provider
from app.ai.rag.vector_index import SearchFilters, get_vector_index
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.principal import Principal
from app.document_processing.normalization.text import normalize_for_matching
from app.repositories.documents import DocumentRepository, UsageRepository


class SearchUnavailableError(AppError):
    status_code = 503
    code = "search_unavailable"
    message = "Search is temporarily unavailable. Please try again shortly."


@dataclass
class SearchResult:
    document_id: uuid.UUID
    filename: str
    chunk_id: uuid.UUID
    page_start: int
    page_end: int
    section: str
    snippet: str
    score: float
    language: str | None
    from_ocr: bool
    low_ocr_confidence: bool
    bboxes: list[dict]


_WORD = re.compile(r"\w+", re.UNICODE)


def make_snippet(content: str, query: str, width: int = 280) -> str:
    """A window of the chunk around the first query term found (accent/alef-insensitive)."""
    # Keep line breaks: lines may differ in direction (Arabic vs English) and are shown separately.
    text = "\n".join(" ".join(line.split()) for line in content.split("\n") if line.strip())
    folded = normalize_for_matching(text)
    terms = sorted(
        {t for t in _WORD.findall(normalize_for_matching(query)) if len(t) > 2},
        key=len,
        reverse=True,
    )
    pos = -1
    for t in terms:
        pos = folded.find(t)
        if pos >= 0:
            break
    # normalize_for_matching can change length (diacritics removed); positions are approximate,
    # so map proportionally and widen the window slightly.
    if pos < 0:
        return text[:width] + ("…" if len(text) > width else "")
    start = max(0, int(pos * len(text) / max(len(folded), 1)) - width // 3)
    end = min(len(text), start + width)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


class SearchService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.docs = DocumentRepository(session)

    async def search(
        self,
        principal: Principal,
        query: str,
        filters: SearchFilters,
        *,
        limit: int = 20,
        mode: str = "hybrid",
    ) -> list[SearchResult]:
        settings = get_settings()
        try:
            embedding = await get_embedding_provider().embed_query(query)
            hits = await get_vector_index().search(
                principal, embedding, filters, limit=limit, mode=mode
            )
        except EmbeddingUnavailableError as exc:
            raise SearchUnavailableError() from exc
        except Exception as exc:  # noqa: BLE001 - Qdrant/network errors
            raise SearchUnavailableError() from exc

        hits = [h for h in hits if h.score >= settings.search_min_score]
        rows = await self.docs.chunks_by_ids(principal, [h.chunk_id for h in hits])
        low = settings.ocr_low_confidence
        results = []
        for h in hits:
            row = rows.get(h.chunk_id)
            if row is None:  # deleted, not yet re-indexed, or not the caller's
                continue
            chunk, doc = row
            results.append(
                SearchResult(
                    document_id=doc.id,
                    filename=doc.filename,
                    chunk_id=chunk.id,
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    section=chunk.section_path,
                    snippet=make_snippet(chunk.content, query),
                    score=round(h.score, 4),
                    language=chunk.language,
                    from_ocr=chunk.has_ocr,
                    low_ocr_confidence=chunk.min_ocr_confidence is not None
                    and chunk.min_ocr_confidence < low,
                    bboxes=chunk.bboxes,
                )
            )
        await UsageRepository(self.session).record(principal.user_id, "searches", 1)
        return results
