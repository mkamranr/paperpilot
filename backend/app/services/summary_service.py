"""Document summaries (spec §4.5) with citations, produced in the background:

map:    chunks are grouped to fit the context budget; each group is summarised into cited
        bullets. Every chunk is "P<chunk_index+1>" so ids are stable across groups.
reduce: the bullets are turned into the requested summary type, keeping the ids.
check:  the result goes through the same citation validation as chat answers.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.prompts.registry import get_prompt
from app.ai.providers.llm import ChatMessage, get_llm
from app.ai.rag.citations import Passage, validate
from app.ai.rag.retrieval import format_passages
from app.core.config import get_settings
from app.core.errors import ConflictError, NotFoundError
from app.core.principal import Principal
from app.core.security import utcnow
from app.document_processing.chunking.chunker import estimate_tokens
from app.models.chat import DocumentSummary
from app.models.document import DocumentChunk, DocumentStatus, JobType, ProcessingJob
from app.repositories.documents import DocumentRepository, JobRepository, UsageRepository

SUMMARY_TYPES = ("quick", "detailed", "executive")


class SummaryService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.docs = DocumentRepository(session)
        self.to_dispatch: list[uuid.UUID] = []

    async def request(
        self, principal: Principal, document_id: uuid.UUID, summary_type: str, language: str
    ) -> DocumentSummary:
        doc = await self.docs.get_for(principal, document_id)
        if doc.status != DocumentStatus.READY or not doc.chunk_count:
            raise ConflictError("The document isn't ready to summarise yet.", code="not_ready")
        summary = await self._find(doc.id, summary_type, language)
        if summary is not None and summary.status in ("queued", "running"):
            return summary  # already in progress
        from app.services.quota_service import guard_ai

        await guard_ai(self.session, principal.user_id)
        if summary is None:
            summary = DocumentSummary(
                document_id=doc.id,
                owner_id=doc.owner_id,
                summary_type=summary_type,
                language=language,
            )
            self.session.add(summary)
        summary.status, summary.error, summary.content, summary.citations = "queued", None, None, []
        await self.session.flush()
        jobs = JobRepository(self.session)
        n = 1
        while await jobs.get_by_key(f"summary:{summary.id}:{n}") is not None:
            n += 1
        job = ProcessingJob(
            job_type=JobType.SUMMARIZE_DOCUMENT,
            owner_id=doc.owner_id,
            document_id=doc.id,
            idempotency_key=f"summary:{summary.id}:{n}",
            payload={"summary_id": str(summary.id)},
            max_attempts=get_settings().job_max_attempts,
            dispatched_at=utcnow(),
        )
        await jobs.add(job)
        await UsageRepository(self.session).record(
            principal.user_id, "summaries", 1, resource_id=summary.id
        )
        self.to_dispatch.append(job.id)
        return summary

    async def _find(self, doc_id: uuid.UUID, kind: str, lang: str) -> DocumentSummary | None:
        stmt = select(DocumentSummary).where(
            DocumentSummary.document_id == doc_id,
            DocumentSummary.summary_type == kind,
            DocumentSummary.language == lang,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get(
        self, principal: Principal, document_id: uuid.UUID, summary_type: str, language: str
    ) -> DocumentSummary:
        doc = await self.docs.get_for(principal, document_id)
        summary = await self._find(doc.id, summary_type, language)
        if summary is None:
            raise NotFoundError("No summary yet.")
        return summary

    def dispatch_pending(self) -> None:
        from app.workers.dispatch import get_dispatcher

        for job_id in self.to_dispatch:
            get_dispatcher().dispatch(JobType.SUMMARIZE_DOCUMENT, job_id)
        self.to_dispatch.clear()


def _passages(chunks: list[DocumentChunk], filename: str, low: float) -> dict[str, Passage]:
    return {
        f"P{c.chunk_index + 1}": Passage(
            marker=f"P{c.chunk_index + 1}",
            chunk_id=str(c.id),
            document_id=str(c.document_id),
            filename=filename,
            page_start=c.page_start,
            page_end=c.page_end,
            content=c.content,
            bboxes=c.bboxes,
            from_ocr=c.has_ocr,
            low_ocr_confidence=c.min_ocr_confidence is not None and c.min_ocr_confidence < low,
        )
        for c in chunks
    }


def _groups(passages: list[Passage], budget: int) -> list[dict[str, Passage]]:
    groups: list[dict[str, Passage]] = [{}]
    used = 0
    for p in passages:
        cost = estimate_tokens(p.content)
        if groups[-1] and used + cost > budget:
            groups.append({})
            used = 0
        groups[-1][p.marker] = p
        used += cost
    return groups


async def generate_summary(
    chunks: list[DocumentChunk],
    filename: str,
    summary_type: str,
    language: str,
    heartbeat=None,  # type: ignore[no-untyped-def]
) -> tuple[str, list[dict], dict]:
    """Returns (content, citations, metadata). Raises LLMUnavailableError on model failure."""
    s = get_settings()
    llm = get_llm()
    lang_name = "Arabic" if language == "ar" else "English"
    all_passages = _passages(chunks, filename, s.ocr_low_confidence)
    map_prompt, reduce_prompt = get_prompt("summary_map"), get_prompt("summary_reduce")

    notes: list[str] = []
    for group in _groups(list(all_passages.values()), s.rag_context_tokens):
        system, user = map_prompt.render(passages=format_passages(group), answer_language=lang_name)
        out = await llm.complete(
            [ChatMessage("system", system), ChatMessage("user", user)],
            temperature=s.default_temperature,
            max_tokens=1200,
        )
        if out.strip().upper() != "NOTHING":
            notes.append(out.strip())
        if heartbeat:
            await heartbeat()

    # Very long documents: condense the notes in rounds until they fit the context budget.
    while len(notes) > 1 and estimate_tokens("\n".join(notes)) > s.rag_context_tokens:
        merged = []
        for i in range(0, len(notes), 2):
            pair = "\n".join(notes[i : i + 2])
            system, user = reduce_prompt.render(
                notes=pair, summary_type="detailed", answer_language=lang_name
            )
            merged.append(
                await llm.complete(
                    [ChatMessage("system", system), ChatMessage("user", user)],
                    temperature=s.default_temperature,
                    max_tokens=1500,
                )
            )
            if heartbeat:
                await heartbeat()
        notes = merged

    system, user = reduce_prompt.render(
        notes="\n".join(notes), summary_type=summary_type, answer_language=lang_name
    )
    final = await llm.complete(
        [ChatMessage("system", system), ChatMessage("user", user)],
        temperature=s.default_temperature,
        max_tokens=s.max_output_tokens,
    )
    validated = validate(final, all_passages, strict=True)
    meta = {
        "segments": [seg.__dict__ for seg in validated.segments],
        "invalid_markers": validated.invalid_markers,
        "unsupported_count": validated.unsupported_count,
        "groups": len(notes),
        "model": llm.name,
        "prompt": f"{map_prompt.id}+{reduce_prompt.id}",
    }
    if validated.status == "not_found":
        return "", [], meta
    return validated.text, [c.__dict__ for c in validated.citations], meta
