import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.extraction import registry, view
from app.ai.extraction.registry import Template
from app.ai.rag.citations import Passage
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError
from app.core.principal import Principal
from app.core.security import utcnow
from app.models.document import DocumentChunk, DocumentStatus, JobType, ProcessingJob
from app.models.extraction import Extraction
from app.repositories.base import OwnedRepository
from app.repositories.documents import DocumentRepository, JobRepository, UsageRepository
from app.services.quota_service import guard_ai


class ExtractionRepository(OwnedRepository[Extraction]):
    model = Extraction


def template_or_error(name: str) -> Template:
    t = registry.get_template(name)
    if t is None:
        raise AppError(f"Unknown template {name!r}.", code="unknown_template")
    return t


class ExtractionService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ExtractionRepository(session)
        self.docs = DocumentRepository(session)
        self.to_dispatch: list[uuid.UUID] = []

    async def suggest(self, principal: Principal, document_id: uuid.UUID) -> list[dict]:
        await self.docs.get_for(principal, document_id)
        rows = await self.session.execute(
            select(DocumentChunk.content)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index)
            .limit(12)
        )
        text = "\n".join(rows.scalars())
        return [{"name": n, "score": s} for n, s in registry.suggest(text)]

    async def create(
        self, principal: Principal, document_id: uuid.UUID, schema_name: str, language: str
    ) -> Extraction:
        t = template_or_error(schema_name)
        doc = await self.docs.get_for(principal, document_id)
        if doc.status != DocumentStatus.READY or not doc.chunk_count:
            raise ConflictError(f"Not ready yet: {doc.filename}", code="not_ready")
        await guard_ai(self.session, principal.user_id)
        ext = Extraction(
            owner_id=principal.user_id,
            organization_id=principal.organization_id,
            document_id=doc.id,
            document_name=doc.filename,
            schema_name=t.name,
            schema_version=t.version,
            language=language,
            status="queued",
            progress={"stage": "queued"},
        )
        self.session.add(ext)
        await self.session.flush()
        job = ProcessingJob(
            job_type=JobType.EXTRACT_DOCUMENT,
            owner_id=principal.user_id,
            document_id=doc.id,
            idempotency_key=f"extract:{ext.id}:1",
            payload={"extraction_id": str(ext.id)},
            max_attempts=get_settings().job_max_attempts,
            dispatched_at=utcnow(),
        )
        await JobRepository(self.session).add(job)
        await UsageRepository(self.session).record(
            principal.user_id, "extractions", 1, resource_id=ext.id
        )
        self.to_dispatch.append(job.id)
        return ext

    async def get(self, principal: Principal, eid: uuid.UUID, *, lock: bool = False) -> Extraction:
        if not lock:
            return await self.repo.get_for(principal, eid)
        stmt = self.repo.scoped(principal, Extraction.id == eid).with_for_update()
        ext = (await self.session.execute(stmt)).scalar_one_or_none()
        if ext is None:
            from app.core.errors import NotFoundError

            raise NotFoundError()
        return ext

    async def list_for(
        self,
        principal: Principal,
        limit: int,
        offset: int,
        document_id: uuid.UUID | None = None,
    ) -> list[Extraction]:
        criteria = [Extraction.document_id == document_id] if document_id else []
        stmt = (
            self.repo.scoped(principal, *criteria)
            .order_by(Extraction.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def delete(self, principal: Principal, eid: uuid.UUID) -> None:
        ext = await self.repo.get_for(principal, eid)
        await self.session.delete(ext)
        await self.session.commit()

    # ------------------------------------------------------------------ corrections
    async def _edit(self, principal: Principal, eid: uuid.UUID, fn) -> Extraction:  # type: ignore[no-untyped-def]
        ext = await self.get(principal, eid, lock=True)
        if ext.status != "complete":
            raise ConflictError("The extraction hasn't finished yet.", code="not_complete")
        t = template_or_error(ext.schema_name)
        try:
            ext.corrections = fn(t, ext.result or {}, ext.corrections or {})
        except view.CorrectionError as exc:
            raise AppError(str(exc), code=exc.code) from exc
        return ext

    async def set_value(self, principal: Principal, eid: uuid.UUID, path: str, value) -> Extraction:  # type: ignore[no-untyped-def]
        return await self._edit(
            principal, eid, lambda t, r, c: view.set_value(t, r, c, path, value)
        )

    async def revert(self, principal: Principal, eid: uuid.UUID, path: str) -> Extraction:
        return await self._edit(principal, eid, lambda t, r, c: view.revert(c, path))

    async def add_row(self, principal: Principal, eid: uuid.UUID, name: str) -> Extraction:
        return await self._edit(principal, eid, lambda t, r, c: view.add_row(t, r, c, name)[0])

    async def remove_row(
        self, principal: Principal, eid: uuid.UUID, name: str, index: int
    ) -> Extraction:
        return await self._edit(
            principal, eid, lambda t, r, c: view.remove_row(t, r, c, name, index)
        )

    def dispatch_pending(self) -> None:
        from app.workers.dispatch import get_dispatcher

        for job_id in self.to_dispatch:
            get_dispatcher().dispatch(JobType.EXTRACT_DOCUMENT, job_id)
        self.to_dispatch.clear()


async def load_passages(session: AsyncSession, document_id: uuid.UUID, filename: str) -> list:
    low = get_settings().ocr_low_confidence
    rows = await session.execute(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == document_id)
        .order_by(DocumentChunk.chunk_index)
    )
    return [
        Passage(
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
        for c in rows.scalars()
    ]
