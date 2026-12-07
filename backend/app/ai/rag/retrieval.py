"""RAG retrieval (spec §4.4): query → hybrid search (owner-filtered) → PostgreSQL ownership
re-check → BGE rerank → relevance threshold → token budget → numbered passages P1..Pn."""

import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers.embeddings import get_embedding_provider
from app.ai.providers.reranker import RerankerUnavailableError, get_reranker
from app.ai.rag.citations import Passage
from app.ai.rag.vector_index import SearchFilters, get_vector_index
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.principal import Principal
from app.document_processing.chunking.chunker import estimate_tokens
from app.repositories.documents import DocumentRepository

log = get_logger(__name__)

_FOLLOW_UP = re.compile(
    r"^\s*(and|also|what about|how about)\b|\b(it|its|this|that|these|those|they|them)\b|"
    r"^\s*(و|ماذا عن|وماذا|وكذلك)|(هذا|هذه|ذلك|تلك|أيضا|أيضاً)",
    re.I,
)


@dataclass
class Retrieval:
    passages: dict[str, Passage]
    query: str
    candidates: int
    reranked: bool
    top_score: float | None
    notes: list[str] = field(default_factory=list)

    @property
    def sufficient(self) -> bool:
        return bool(self.passages)


def retrieval_query(question: str, previous_question: str | None) -> str:
    """Follow-ups like "and what about probation?" are searched together with the previous
    question, so retrieval keeps the topic without an extra LLM call."""
    words = len(question.split())
    if previous_question and (words <= 3 or _FOLLOW_UP.search(question)):
        return f"{previous_question}\n{question}"
    return question


async def retrieve(
    session: AsyncSession,
    principal: Principal,
    question: str,
    document_ids: list[uuid.UUID],
    previous_question: str | None = None,
) -> Retrieval:
    import time

    from app.core.metrics import RETRIEVAL_LATENCY

    start = time.perf_counter()
    try:
        return await _retrieve(session, principal, question, document_ids, previous_question)
    finally:
        RETRIEVAL_LATENCY.observe(time.perf_counter() - start)


async def _retrieve(
    session: AsyncSession,
    principal: Principal,
    question: str,
    document_ids: list[uuid.UUID],
    previous_question: str | None = None,
) -> Retrieval:
    s = get_settings()
    query = retrieval_query(question, previous_question)
    embedding = await get_embedding_provider().embed_query(query)
    hits = await get_vector_index().search(
        principal,
        embedding,
        SearchFilters(document_ids=document_ids or None),
        limit=s.rag_candidates,
    )
    rows = await DocumentRepository(session).chunks_by_ids(principal, [h.chunk_id for h in hits])
    candidates = [(h, rows[h.chunk_id]) for h in hits if h.chunk_id in rows]
    notes: list[str] = []

    scored: list[tuple[float, object, object]]
    reranked = False
    if s.reranker_enabled and candidates:
        try:
            texts = [
                f"{c.section_path}\n{c.content}" if c.section_path else c.content
                for _, (c, _) in candidates
            ]
            scores = await get_reranker().rerank(query, texts)
            scored = sorted(
                ((sc, c, d) for sc, (_, (c, d)) in zip(scores, candidates, strict=True)),
                key=lambda x: x[0],
                reverse=True,
            )
            scored = [x for x in scored if x[0] >= s.rag_min_rerank_score]
            reranked = True
        except RerankerUnavailableError:
            log.warning("reranker_unavailable_using_fusion_order")
            notes.append("reranker_unavailable")
            scored = [(h.score, c, d) for h, (c, d) in candidates]
    else:
        scored = [(h.score, c, d) for h, (c, d) in candidates]

    low = s.ocr_low_confidence
    passages: dict[str, Passage] = {}
    budget = s.rag_context_tokens
    for score, chunk, doc in scored[: s.rag_top_k]:
        cost = estimate_tokens(chunk.content)  # type: ignore[attr-defined]
        if passages and cost > budget:
            break
        budget -= cost
        marker = f"P{len(passages) + 1}"
        passages[marker] = Passage(
            marker=marker,
            chunk_id=str(chunk.id),  # type: ignore[attr-defined]
            document_id=str(doc.id),  # type: ignore[attr-defined]
            filename=doc.filename,  # type: ignore[attr-defined]
            page_start=chunk.page_start,  # type: ignore[attr-defined]
            page_end=chunk.page_end,  # type: ignore[attr-defined]
            content=chunk.content,  # type: ignore[attr-defined]
            bboxes=chunk.bboxes,  # type: ignore[attr-defined]
            from_ocr=chunk.has_ocr,  # type: ignore[attr-defined]
            low_ocr_confidence=chunk.min_ocr_confidence is not None  # type: ignore[attr-defined]
            and chunk.min_ocr_confidence < low,  # type: ignore[attr-defined]
            score=round(float(score), 4),
        )
    return Retrieval(
        passages,
        query,
        len(candidates),
        reranked,
        scored[0][0] if scored else None,
        notes,
    )


def format_passages(passages: dict[str, Passage]) -> str:
    """Passages as tagged blocks. Document text cannot close the tag (prompt-injection guard)."""
    blocks = []
    for p in passages.values():
        pages = str(p.page_start) if p.page_start == p.page_end else f"{p.page_start}-{p.page_end}"
        name = p.filename.replace('"', "'")
        body = re.sub(r"</?\s*passages?\b[^>]*>", "[tag removed]", p.content, flags=re.I)
        ocr = ' source="ocr"' if p.from_ocr else ""
        blocks.append(
            f'<passage id="{p.marker}" document="{name}" pages="{pages}"{ocr}>\n{body}\n</passage>'
        )
    return "\n\n".join(blocks)
