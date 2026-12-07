"""Background job logic, written as plain async functions so it can be tested without Celery.

Failure model:
- ExtractionError  -> permanent. Document FAILED with a user-safe message; job FAILED.
- anything else    -> transient (DB, storage, crash). Job goes back to QUEUED and is retried with
                      backoff until max_attempts, then DEAD and the document FAILED.
- worker killed    -> job stays RUNNING with a stale heartbeat; `recover_jobs` re-queues it.
"""

import asyncio
import os
import socket
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import delete

from app.ai.providers.embeddings import get_embedding_provider
from app.ai.rag.vector_index import IndexedChunk, get_vector_index
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import utcnow
from app.db.session import get_sessionmaker
from app.document_processing.chunking.chunker import Chunker, estimate_tokens
from app.document_processing.normalization.text import combine_languages
from app.document_processing.ocr import engines as ocr_engines
from app.document_processing.ocr.pages import ocr_page
from app.document_processing.parsers import ExtractionError, parse
from app.document_processing.types import ParsedDocument
from app.models.document import (
    Document,
    DocumentChunk,
    DocumentPage,
    DocumentStatus,
    JobStatus,
    JobType,
    OcrStatus,
    ProcessingJob,
)
from app.repositories.documents import DocumentRepository, JobRepository, UsageRepository
from app.storage import get_storage

log = get_logger(__name__)

WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
GENERIC_FAILURE = "Processing failed after several attempts. Please try again later."
INDEX_FAILURE = (
    "The text was extracted, but indexing for search failed after several attempts. "
    "Retry later or contact your administrator."
)
EMBED_BATCH = 16


@dataclass
class RetryLater(Exception):
    """Raised to ask the queue to retry the job after `countdown` seconds."""

    countdown: int


def backoff_seconds(attempt: int) -> int:
    return min(30 * 2 ** (attempt - 1), 600)  # 30s, 60s, 120s ... capped at 10 min


async def _handle_transient(job_id: uuid.UUID, exc: BaseException) -> str:
    """Record a transient failure in a fresh transaction. Raises RetryLater, or returns
    "dead" once all attempts are used up."""
    async with get_sessionmaker()() as session:
        job = await JobRepository(session).get(job_id)
        if job is None:
            return "dead"
        job.last_error = type(exc).__name__  # never store messages that may contain content
        doc = (
            await DocumentRepository(session).get_for_update(job.document_id)
            if job.document_id
            else None
        )
        if job.attempts >= job.max_attempts:
            job.status = JobStatus.DEAD
            job.finished_at = utcnow()
            if (
                doc is not None
                and doc.deleted_at is None
                and job.job_type in (JobType.PROCESS_DOCUMENT, JobType.INDEX_DOCUMENT)
            ):
                doc.status = DocumentStatus.FAILED
                doc.processing_error = (
                    INDEX_FAILURE if job.job_type == JobType.INDEX_DOCUMENT else GENERIC_FAILURE
                )
            await session.commit()
            log.error("job_dead", job_id=str(job_id), error=job.last_error)
            return "dead"
        job.status = JobStatus.QUEUED
        job.dispatched_at = utcnow()
        if doc is not None and doc.deleted_at is None and job.job_type == JobType.PROCESS_DOCUMENT:
            doc.status = DocumentStatus.QUEUED
        attempts = job.attempts
        await session.commit()
    log.warning(
        "job_retry_scheduled", job_id=str(job_id), attempt=attempts, error=type(exc).__name__
    )
    raise RetryLater(backoff_seconds(attempts)) from exc


async def _claim(session, job_id: uuid.UUID) -> ProcessingJob | None:  # type: ignore[no-untyped-def]
    job = await JobRepository(session).claim(
        job_id, WORKER_ID, get_settings().job_stale_after_seconds
    )
    await session.commit()
    if job is None:
        log.info("job_not_claimable", job_id=str(job_id))
    return job


async def _set_status(document_id: uuid.UUID, job_id: uuid.UUID, status: DocumentStatus) -> bool:
    """Update the visible status + heartbeat. Returns False if the document was deleted."""
    async with get_sessionmaker()() as session:
        doc = await DocumentRepository(session).get_for_update(document_id)
        if doc is None or doc.deleted_at is not None:
            return False
        doc.status = status
        await JobRepository(session).heartbeat(job_id)
        await session.commit()
        return True


async def _finish_cancelled(job_id: uuid.UUID) -> None:
    async with get_sessionmaker()() as session:
        job = await JobRepository(session).get(job_id)
        if job is not None:
            job.status = JobStatus.CANCELLED
            job.finished_at = utcnow()
            await session.commit()


async def process_document(job_id: uuid.UUID) -> str:
    """Parse -> OCR flagged pages -> chunk -> save; then hand over to an index job."""
    settings = get_settings()
    async with get_sessionmaker()() as session:
        job = await _claim(session, job_id)
        if job is None:
            return "skipped"
        document_id = job.document_id
        doc = await session.get(Document, document_id) if document_id else None
        if doc is None or doc.deleted_at is not None:
            await _finish_cancelled(job_id)
            return "cancelled"
        storage_key, file_type, owner_id = doc.storage_key, doc.file_type, doc.owner_id

    assert document_id is not None
    try:
        if not await _set_status(document_id, job_id, DocumentStatus.PROCESSING):
            await _finish_cancelled(job_id)
            return "cancelled"
        data = await get_storage().get_bytes(storage_key)

        if not await _set_status(document_id, job_id, DocumentStatus.EXTRACTING):
            await _finish_cancelled(job_id)
            return "cancelled"
        parsed: ParsedDocument = await asyncio.to_thread(
            parse, file_type, data, max_pages=settings.max_pages_per_document
        )

        engine = ocr_engines.get_engine()
        pending = [p for p in parsed.pages if p.needs_ocr]
        if pending and engine is not None:
            if not await _set_status(document_id, job_id, DocumentStatus.OCR_PROCESSING):
                await _finish_cancelled(job_id)
                return "cancelled"
            for page in pending:
                await asyncio.to_thread(ocr_page, page, file_type, data, engine)
                await _heartbeat(job_id)
        del data

        if not await _set_status(document_id, job_id, DocumentStatus.CHUNKING):
            await _finish_cancelled(job_id)
            return "cancelled"
        provider = get_embedding_provider()
        counter = provider.count_tokens if provider.count_tokens("probe") else estimate_tokens
        chunker = Chunker(
            settings.chunk_target_tokens,
            settings.chunk_overlap_tokens,
            settings.chunk_max_tokens,
            counter,  # type: ignore[arg-type]
        )
        chunks = await asyncio.to_thread(chunker.chunk, parsed)
    except ExtractionError as exc:
        await _fail_permanently(job_id, document_id, str(exc))
        return "failed"
    except Exception as exc:  # noqa: BLE001 - classified as transient
        return await _handle_transient(job_id, exc)

    index_job_id: uuid.UUID | None = None
    try:
        async with get_sessionmaker()() as session:
            docs = DocumentRepository(session)
            doc = await docs.get_for_update(document_id)
            job = await JobRepository(session).get(job_id)
            assert job is not None
            if doc is None or doc.deleted_at is not None:
                job.status = JobStatus.CANCELLED
                job.finished_at = utcnow()
                await session.commit()
                return "cancelled"

            await docs.replace_pages(
                document_id,
                [
                    DocumentPage(
                        document_id=document_id,
                        page_number=p.page_number,
                        extracted_text=p.text,
                        char_count=len(p.text),
                        needs_ocr=p.needs_ocr,
                        ocr_used=p.ocr_used,
                        ocr_confidence=p.ocr_confidence,
                        ocr_engine=p.ocr_engine,
                        language=p.language,
                        width=p.width,
                        height=p.height,
                        metadata_={"blocks": [b.to_json() for b in p.blocks]},
                    )
                    for p in parsed.pages
                ],
            )
            await docs.replace_chunks(
                document_id,
                [
                    DocumentChunk(
                        document_id=document_id,
                        owner_id=owner_id,
                        chunk_index=c.chunk_index,
                        content=c.content,
                        token_count=c.token_count,
                        page_start=c.page_start,
                        page_end=c.page_end,
                        section_path=c.section_path,
                        bboxes=c.bboxes,
                        language=c.language,
                        has_ocr=c.has_ocr,
                        min_ocr_confidence=c.min_ocr_confidence,
                    )
                    for c in chunks
                ],
            )
            ocr_pages = [p for p in parsed.pages if p.ocr_used]
            still_needs_ocr = any(p.needs_ocr for p in parsed.pages)
            confs = [p.ocr_confidence for p in ocr_pages if p.ocr_confidence is not None]
            doc.page_count = len(parsed.pages)
            doc.language = combine_languages([p.language for p in parsed.pages])
            doc.parser = parsed.parser
            doc.ocr_engine = ocr_pages[0].ocr_engine if ocr_pages else None
            doc.ocr_confidence = round(sum(confs) / len(confs), 4) if confs else None
            if still_needs_ocr:
                # No engine installed, or the engine found no text at all on some pages.
                doc.ocr_status = OcrStatus.FAILED if ocr_pages else OcrStatus.PENDING
            else:
                doc.ocr_status = OcrStatus.COMPLETED if ocr_pages else OcrStatus.NOT_NEEDED
            doc.extraction_status = "completed"
            from app.security.sensitive import summarize as sensitive_summary

            doc.metadata_ = {
                **(doc.metadata_ or {}),
                "sensitive": sensitive_summary((p.page_number, p.text) for p in parsed.pages),
            }
            doc.chunk_count = len(chunks)
            doc.processing_error = None
            doc.processed_at = utcnow()
            job.status = JobStatus.SUCCEEDED
            job.finished_at = utcnow()
            job.last_error = None
            await UsageRepository(session).record(
                owner_id, "pages_processed", len(parsed.pages), resource_id=document_id
            )
            if ocr_pages:
                await UsageRepository(session).record(
                    owner_id, "pages_ocr", len(ocr_pages), resource_id=document_id
                )
            if chunks:
                doc.status = DocumentStatus.INDEXING
                index_job = await _create_index_job(session, doc)
                index_job_id = index_job.id
            else:
                # Nothing to index (e.g. a blank scan): the document is ready but unsearchable.
                doc.status = DocumentStatus.READY
            await session.commit()
    except Exception as exc:  # noqa: BLE001
        return await _handle_transient(job_id, exc)

    if index_job_id is not None:
        from app.workers.dispatch import get_dispatcher

        get_dispatcher().dispatch(JobType.INDEX_DOCUMENT, index_job_id)
    log.info(
        "document_processed",
        document_id=str(document_id),
        pages=len(parsed.pages),
        chunks=len(chunks),
    )
    return "succeeded"


async def _create_index_job(session, doc: Document) -> ProcessingJob:  # type: ignore[no-untyped-def]
    jobs = JobRepository(session)
    n = 1
    while await jobs.get_by_key(f"index:{doc.id}:{n}") is not None:
        n += 1
    job = ProcessingJob(
        job_type=JobType.INDEX_DOCUMENT,
        owner_id=doc.owner_id,
        document_id=doc.id,
        idempotency_key=f"index:{doc.id}:{n}",
        max_attempts=get_settings().job_max_attempts,
        dispatched_at=utcnow(),
    )
    await jobs.add(job)
    return job


async def _heartbeat(job_id: uuid.UUID) -> None:
    async with get_sessionmaker()() as session:
        await JobRepository(session).heartbeat(job_id)
        await session.commit()


async def index_document(job_id: uuid.UUID) -> str:
    """Embed the document's chunks and (re)write its points in the vector index."""
    async with get_sessionmaker()() as session:
        job = await _claim(session, job_id)
        if job is None:
            return "skipped"
        document_id = job.document_id
        doc = await session.get(Document, document_id) if document_id else None
        if doc is None or doc.deleted_at is not None:
            await _finish_cancelled(job_id)
            return "cancelled"
        owner_id, org_id = doc.owner_id, doc.organization_id
        document_type, file_type = doc.document_type, doc.file_type
        chunks = await DocumentRepository(session).chunks(doc.id)
        payload = [
            (
                c.id,
                c.chunk_index,
                c.page_start,
                c.page_end,
                c.language,
                f"{c.section_path}\n{c.content}" if c.section_path else c.content,
            )
            for c in chunks
        ]

    assert document_id is not None
    try:
        if not await _set_status(document_id, job_id, DocumentStatus.INDEXING):
            await _finish_cancelled(job_id)
            return "cancelled"
        provider = get_embedding_provider()
        index = get_vector_index()
        items: list[IndexedChunk] = []
        for i in range(0, len(payload), EMBED_BATCH):
            batch = payload[i : i + EMBED_BATCH]
            vectors = await provider.embed_documents([b[5] for b in batch])
            for (cid, idx, p0, p1, lang, _), emb in zip(batch, vectors, strict=True):
                items.append(
                    IndexedChunk(
                        cid,
                        document_id,
                        owner_id,
                        org_id,
                        idx,
                        p0,
                        p1,
                        lang,
                        document_type,
                        file_type,
                        emb,
                    )
                )
            await _heartbeat(job_id)
        # Idempotent: drop any points from a previous attempt or an older model first.
        await index.delete_document(document_id)
        await index.upsert(items)
    except Exception as exc:  # noqa: BLE001 - incl. EmbeddingUnavailableError: transient
        return await _handle_transient(job_id, exc)

    try:
        async with get_sessionmaker()() as session:
            docs = DocumentRepository(session)
            doc = await docs.get_for_update(document_id)
            job = await JobRepository(session).get(job_id)
            assert job is not None
            now = utcnow()
            if doc is None or doc.deleted_at is not None:
                # Deleted while indexing: remove what we just wrote.
                job.status = JobStatus.CANCELLED
                job.finished_at = now
                await session.commit()
                await get_vector_index().delete_document(document_id)
                return "cancelled"
            await docs.mark_chunks_indexed(document_id, provider.name, now)
            doc.status = DocumentStatus.READY
            doc.embedding_model = provider.name
            doc.indexed_at = now
            doc.processing_error = None
            job.status = JobStatus.SUCCEEDED
            job.finished_at = now
            await UsageRepository(session).record(
                owner_id, "embeddings", len(items), resource_id=document_id
            )
            await session.commit()
    except Exception as exc:  # noqa: BLE001
        return await _handle_transient(job_id, exc)
    log.info("document_indexed", document_id=str(document_id), chunks=len(items))
    return "succeeded"


async def summarize_document(job_id: uuid.UUID) -> str:
    from app.ai.providers.llm import LLMUnavailableError
    from app.models.chat import DocumentSummary
    from app.services.summary_service import generate_summary

    async with get_sessionmaker()() as session:
        job = await _claim(session, job_id)
        if job is None:
            return "skipped"
        summary_id = uuid.UUID(job.payload["summary_id"])
        summary = await session.get(DocumentSummary, summary_id)
        doc = await session.get(Document, job.document_id) if job.document_id else None
        if summary is None or doc is None or doc.deleted_at is not None:
            await _finish_cancelled(job_id)
            return "cancelled"
        summary.status = "running"
        chunks = await DocumentRepository(session).chunks(doc.id)
        filename, kind, lang = doc.filename, summary.summary_type, summary.language
        await session.commit()

    try:
        content, citations, meta = await generate_summary(
            chunks, filename, kind, lang, heartbeat=lambda: _heartbeat(job_id)
        )
    except LLMUnavailableError as exc:
        result = await _handle_transient(job_id, exc)
        await _set_summary_failed(summary_id, job_id)
        return result
    except Exception as exc:  # noqa: BLE001
        result = await _handle_transient(job_id, exc)
        await _set_summary_failed(summary_id, job_id)
        return result

    async with get_sessionmaker()() as session:
        summary = await session.get(DocumentSummary, summary_id)
        job = await JobRepository(session).get(job_id)
        assert job is not None
        if summary is not None:
            summary.status = "complete" if content else "empty"
            summary.content = content or None
            summary.citations = citations
            summary.metadata_ = meta
            summary.model_name = meta.get("model")
            summary.prompt_version = meta.get("prompt")
            summary.error = None
        job.status = JobStatus.SUCCEEDED
        job.finished_at = utcnow()
        await session.commit()
    return "succeeded"


async def compare_documents(job_id: uuid.UUID) -> str:
    from app.ai.comparison.engine import compare
    from app.models.comparison import Comparison, ComparisonDifference
    from app.services.comparison_service import load_pages

    async with get_sessionmaker()() as session:
        job = await _claim(session, job_id)
        if job is None:
            return "skipped"
        cid = uuid.UUID(job.payload["comparison_id"])
        cmp = await session.get(Comparison, cid)
        if cmp is None or cmp.document_a_id is None or cmp.document_b_id is None:
            await _finish_cancelled(job_id)
            return "cancelled"
        cmp.status, cmp.progress = "running", {"stage": "aligning"}
        pages_a = await load_pages(session, cmp.document_a_id)
        pages_b = await load_pages(session, cmp.document_b_id)
        policy = cmp.severity_policy or get_settings().comparison_severity_policy
        await session.commit()

    async def stage(name: str) -> None:
        async with get_sessionmaker()() as s2:
            c = await s2.get(Comparison, cid)
            if c is not None:
                c.progress = {"stage": name}
            await JobRepository(s2).heartbeat(job_id)
            await s2.commit()

    try:
        await stage("analysing")
        result = await compare(pages_a, pages_b, policy=policy, use_llm=True)
    except Exception as exc:  # noqa: BLE001
        outcome = await _handle_transient(job_id, exc)
        async with get_sessionmaker()() as session:
            c = await session.get(Comparison, cid)
            job = await JobRepository(session).get(job_id)
            if c is not None and job is not None and job.status == JobStatus.DEAD:
                c.status, c.error = "failed", "The comparison could not be completed."
                await session.commit()
        return outcome

    async with get_sessionmaker()() as session:
        cmp = await session.get(Comparison, cid)
        job = await JobRepository(session).get(job_id)
        assert job is not None
        if cmp is None:  # deleted meanwhile
            job.status, job.finished_at = JobStatus.CANCELLED, utcnow()
            await session.commit()
            return "cancelled"
        await session.execute(
            delete(ComparisonDifference).where(ComparisonDifference.comparison_id == cid)
        )
        session.add_all(
            ComparisonDifference(
                comparison_id=cid,
                number=d.number,
                category=d.category,
                severity=d.severity,
                original_text=d.original_text,
                revised_text=d.revised_text,
                explanation=d.explanation,
                original_page=d.original_page,
                revised_page=d.revised_page,
                confidence=d.confidence,
                review_recommended=d.review_recommended,
                metadata_=d.metadata,
            )
            for d in result.differences
        )
        cmp.alignment = {"rows": result.rows, "a": result.units_a, "b": result.units_b}
        cmp.stats = {**result.stats, "llm_used": result.llm_used, "llm_note": result.llm_note}
        cmp.summary = result.summary
        cmp.status, cmp.progress, cmp.error = "complete", {"stage": "complete"}, None
        cmp.model_name = result.stats.get("model")
        cmp.prompt_version = "comparison_classify.v1" if result.llm_used else None
        cmp.completed_at = utcnow()
        job.status, job.finished_at = JobStatus.SUCCEEDED, utcnow()
        await session.commit()
    return "succeeded"


async def verify_translation(job_id: uuid.UUID) -> str:
    from app.ai.translation.engine import LanguagePairError, verify
    from app.models.comparison import Comparison, ComparisonDifference
    from app.services.comparison_service import load_pages

    async with get_sessionmaker()() as session:
        job = await _claim(session, job_id)
        if job is None:
            return "skipped"
        cid = uuid.UUID(job.payload["comparison_id"])
        cmp = await session.get(Comparison, cid)
        if cmp is None or cmp.document_a_id is None or cmp.document_b_id is None:
            await _finish_cancelled(job_id)
            return "cancelled"
        cmp.status, cmp.progress = "running", {"stage": "aligning"}
        pages_src = await load_pages(session, cmp.document_a_id)
        pages_tgt = await load_pages(session, cmp.document_b_id)
        ui_lang = (cmp.options or {}).get("ui_language", "en")
        await session.commit()

    try:
        await _heartbeat(job_id)
        result = await verify(pages_src, pages_tgt, ui_lang=ui_lang, use_llm=True)
    except LanguagePairError as exc:
        async with get_sessionmaker()() as session:
            c = await session.get(Comparison, cid)
            job = await JobRepository(session).get(job_id)
            if c is not None:
                c.status, c.error, c.progress = "failed", str(exc), {"stage": "failed"}
            if job is not None:
                job.status, job.finished_at, job.last_error = (
                    JobStatus.FAILED,
                    utcnow(),
                    "LanguagePairError",
                )
            await session.commit()
        return "failed"
    except Exception as exc:  # noqa: BLE001
        outcome = await _handle_transient(job_id, exc)
        async with get_sessionmaker()() as session:
            c = await session.get(Comparison, cid)
            job = await JobRepository(session).get(job_id)
            if c is not None and job is not None and job.status == JobStatus.DEAD:
                c.status, c.error = "failed", "The verification could not be completed."
                await session.commit()
        return outcome

    async with get_sessionmaker()() as session:
        cmp = await session.get(Comparison, cid)
        job = await JobRepository(session).get(job_id)
        assert job is not None
        if cmp is None:
            job.status, job.finished_at = JobStatus.CANCELLED, utcnow()
            await session.commit()
            return "cancelled"
        await session.execute(
            delete(ComparisonDifference).where(ComparisonDifference.comparison_id == cid)
        )
        session.add_all(
            ComparisonDifference(
                comparison_id=cid,
                number=d.number,
                category="TRANSLATION_MISMATCH",
                severity=d.severity,
                original_text=d.source_text,
                revised_text=d.target_text,
                explanation=d.explanation,
                original_page=d.source_page,
                revised_page=d.target_page,
                confidence=d.confidence,
                review_recommended=d.review_recommended,
                metadata_={
                    **d.metadata,
                    "mismatch_type": d.mismatch_type,
                    "classification": d.classification,
                },
            )
            for d in result.differences
        )
        cmp.alignment = {"rows": result.rows, "a": result.source_units, "b": result.target_units}
        cmp.stats = result.stats
        cmp.summary = result.summary
        cmp.status, cmp.progress, cmp.error = "complete", {"stage": "complete"}, None
        cmp.model_name = result.stats.get("model")
        cmp.prompt_version = "translation_check.v1" if result.stats.get("llm_used") else None
        cmp.completed_at = utcnow()
        job.status, job.finished_at = JobStatus.SUCCEEDED, utcnow()
        await session.commit()
    return "succeeded"


async def extract_document(job_id: uuid.UUID) -> str:
    from app.ai.extraction.engine import extract
    from app.ai.extraction.registry import get_template
    from app.models.extraction import Extraction
    from app.services.extraction_service import load_passages

    async with get_sessionmaker()() as session:
        job = await _claim(session, job_id)
        if job is None:
            return "skipped"
        eid = uuid.UUID(job.payload["extraction_id"])
        ext = await session.get(Extraction, eid)
        if ext is None:
            await _finish_cancelled(job_id)
            return "cancelled"
        template = get_template(ext.schema_name)
        ext.status, ext.progress = "running", {"stage": "extracting"}
        passages = await load_passages(session, ext.document_id, ext.document_name)
        await session.commit()

    if template is None:
        async with get_sessionmaker()() as session:
            ext = await session.get(Extraction, eid)
            job = await JobRepository(session).get(job_id)
            if ext is not None:
                ext.status, ext.error = "failed", "The template is no longer available."
            if job is not None:
                job.status, job.finished_at = JobStatus.FAILED, utcnow()
            await session.commit()
        return "failed"

    try:
        await _heartbeat(job_id)
        result = await extract(template, passages, use_llm=True)
    except Exception as exc:  # noqa: BLE001
        outcome = await _handle_transient(job_id, exc)
        async with get_sessionmaker()() as session:
            ext = await session.get(Extraction, eid)
            job = await JobRepository(session).get(job_id)
            if ext is not None and job is not None and job.status == JobStatus.DEAD:
                ext.status, ext.error = "failed", "The extraction could not be completed."
                await session.commit()
        return outcome

    async with get_sessionmaker()() as session:
        ext = await session.get(Extraction, eid)
        job = await JobRepository(session).get(job_id)
        assert job is not None
        if ext is None:
            job.status, job.finished_at = JobStatus.CANCELLED, utcnow()
            await session.commit()
            return "cancelled"
        ext.result = {"entries": result.entries, "rows": result.rows}
        ext.stats = result.stats
        ext.model_name, ext.prompt_version = result.model_name, result.prompt_version
        ext.status, ext.progress, ext.error = "complete", {"stage": "complete"}, None
        ext.completed_at = utcnow()
        job.status, job.finished_at = JobStatus.SUCCEEDED, utcnow()
        await session.commit()
    return "succeeded"


async def _set_summary_failed(summary_id: uuid.UUID, job_id: uuid.UUID) -> None:
    """Mark the summary failed only when its job has given up (dead); otherwise it's retrying."""
    from app.models.chat import DocumentSummary

    async with get_sessionmaker()() as session:
        job = await JobRepository(session).get(job_id)
        summary = await session.get(DocumentSummary, summary_id)
        if summary is not None and job is not None:
            summary.status = "failed" if job.status == JobStatus.DEAD else "queued"
            summary.error = (
                "The AI model was unavailable. Please try again later."
                if job.status == JobStatus.DEAD
                else None
            )
            await session.commit()


async def _fail_permanently(job_id: uuid.UUID, document_id: uuid.UUID, message: str) -> None:
    async with get_sessionmaker()() as session:
        doc = await DocumentRepository(session).get_for_update(document_id)
        job = await JobRepository(session).get(job_id)
        if job is not None:
            job.status = JobStatus.FAILED
            job.finished_at = utcnow()
            job.last_error = "ExtractionError"
        if doc is not None and doc.deleted_at is None:
            doc.status = DocumentStatus.FAILED
            doc.processing_error = message
            doc.extraction_status = "failed"
        await session.commit()
    log.info("document_failed", document_id=str(document_id))


async def delete_document(job_id: uuid.UUID) -> str:
    async with get_sessionmaker()() as session:
        job = await _claim(session, job_id)
        if job is None:
            return "skipped"
        document_id = job.document_id
    try:
        async with get_sessionmaker()() as session:
            docs = DocumentRepository(session)
            doc = await docs.get_for_update(document_id) if document_id else None
            if doc is not None:
                await get_vector_index().delete_document(doc.id)
                await get_storage().delete(doc.storage_key)
                await docs.delete_pages(doc.id)
                await docs.delete_chunks(doc.id)
                from app.services.comparison_service import delete_for_document

                await delete_for_document(session, doc.id)
                from app.models.extraction import Extraction

                await session.execute(delete(Extraction).where(Extraction.document_id == doc.id))
                doc.status = DocumentStatus.DELETED
                doc.filename = "deleted"
                doc.processing_error = None
                doc.deleted_at = doc.deleted_at or utcnow()
            job = await JobRepository(session).get(job_id)
            assert job is not None
            job.status = JobStatus.SUCCEEDED
            job.finished_at = utcnow()
            await session.commit()
    except Exception as exc:  # noqa: BLE001
        return await _handle_transient(job_id, exc)
    return "succeeded"


async def recover_jobs() -> dict[str, int]:
    """Periodic sweep (scheduler): re-dispatch jobs whose queue message was lost and re-queue
    jobs whose worker died. Safe to run concurrently (row locks with SKIP LOCKED)."""
    from app.workers.dispatch import get_dispatcher

    s = get_settings()
    now = utcnow()
    redispatch: list[tuple[str, uuid.UUID]] = []
    dead = 0
    async with get_sessionmaker()() as session:
        jobs = JobRepository(session)
        for job in await jobs.stale_queued(now - timedelta(seconds=s.job_queued_grace_seconds)):
            job.dispatched_at = now
            redispatch.append((job.job_type, job.id))
        for job in await jobs.stale_running(now - timedelta(seconds=s.job_stale_after_seconds)):
            if job.attempts >= job.max_attempts:
                job.status = JobStatus.DEAD
                job.finished_at = now
                job.last_error = "WorkerLost"
                dead += 1
                if job.document_id and job.job_type in (
                    JobType.PROCESS_DOCUMENT,
                    JobType.INDEX_DOCUMENT,
                ):
                    doc = await DocumentRepository(session).get_for_update(job.document_id)
                    if doc is not None and doc.deleted_at is None:
                        doc.status = DocumentStatus.FAILED
                        doc.processing_error = (
                            INDEX_FAILURE
                            if job.job_type == JobType.INDEX_DOCUMENT
                            else GENERIC_FAILURE
                        )
            else:
                job.status = JobStatus.QUEUED
                job.dispatched_at = now
                job.last_error = "WorkerLost"
                redispatch.append((job.job_type, job.id))
        await session.commit()
    dispatcher = get_dispatcher()
    for job_type, job_id in redispatch:
        dispatcher.dispatch(job_type, job_id)
    if redispatch or dead:
        log.warning("jobs_recovered", redispatched=len(redispatch), dead=dead)
    return {"redispatched": len(redispatch), "dead": dead}


async def admin_retry_job(job_id: uuid.UUID) -> ProcessingJob | None:
    """Give a DEAD/FAILED job a fresh set of attempts."""
    async with get_sessionmaker()() as session:
        job = await JobRepository(session).get(job_id)
        if job is None or job.status not in (JobStatus.DEAD, JobStatus.FAILED):
            return job
        job.status = JobStatus.QUEUED
        job.attempts = 0
        job.dispatched_at = utcnow()
        job.finished_at = None
        if job.document_id and job.job_type in (JobType.PROCESS_DOCUMENT, JobType.INDEX_DOCUMENT):
            doc = await DocumentRepository(session).get_for_update(job.document_id)
            if doc is not None and doc.deleted_at is None:
                doc.status = (
                    DocumentStatus.INDEXING
                    if job.job_type == JobType.INDEX_DOCUMENT
                    else DocumentStatus.QUEUED
                )
                doc.processing_error = None
        await session.commit()
        return job


async def retention_sweep() -> dict[str, int]:
    from app.services.retention_service import sweep

    async with get_sessionmaker()() as session:
        counts, service = await sweep(session)
        await session.commit()
    service.dispatch_pending()
    if any(counts.values()):
        log.info("retention_sweep", **counts)
    return counts
