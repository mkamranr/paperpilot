import uuid
from datetime import datetime, timedelta

from sqlalchemy import Select, delete, func, or_, select, update

from app.core.principal import Principal
from app.core.security import utcnow
from app.models.document import (
    IN_PROGRESS_STATUSES,
    Document,
    DocumentChunk,
    DocumentPage,
    JobStatus,
    ProcessingJob,
    UsageEvent,
)
from app.repositories.base import OwnedRepository, Repository


class DocumentRepository(OwnedRepository[Document]):
    model = Document

    def _filtered(
        self, principal: Principal, *, status: str | None, q: str | None
    ) -> Select[tuple[Document]]:
        stmt = self.scoped(principal)
        if status:
            stmt = stmt.where(Document.status == status)
        if q:
            stmt = stmt.where(Document.filename.ilike(f"%{_escape_like(q)}%", escape="\\"))
        return stmt

    async def search(
        self,
        principal: Principal,
        *,
        limit: int,
        offset: int,
        status: str | None = None,
        q: str | None = None,
    ) -> tuple[list[Document], int]:
        stmt = self._filtered(principal, status=status, q=q)
        total = (
            await self.session.execute(select(func.count()).select_from(stmt.subquery()))
        ).scalar_one()
        rows = await self.session.execute(
            stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset)
        )
        return list(rows.scalars()), int(total)

    async def find_duplicate(self, principal: Principal, checksum: str) -> Document | None:
        stmt = self.scoped(principal, Document.checksum == checksum)
        return (await self.session.execute(stmt)).scalars().first()

    async def count_in_progress(self, principal: Principal) -> int:
        stmt = self.scoped(principal, Document.status.in_(IN_PROGRESS_STATUSES))
        return int(
            (
                await self.session.execute(select(func.count()).select_from(stmt.subquery()))
            ).scalar_one()
        )

    async def counts(self, principal: Principal) -> tuple[int, int]:
        base = self.scoped(principal).subquery()
        total = (await self.session.execute(select(func.count()).select_from(base))).scalar_one()
        busy = await self.count_in_progress(principal)
        return int(total), busy

    async def get_for_update(self, document_id: uuid.UUID) -> Document | None:
        """Unscoped, row-locked load for background workers (jobs are already authorised)."""
        stmt = select(Document).where(Document.id == document_id).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_active_ids_for_owner(self, owner_id: uuid.UUID) -> list[uuid.UUID]:
        stmt = select(Document.id).where(
            Document.owner_id == owner_id, Document.deleted_at.is_(None)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def pages(self, document_id: uuid.UUID) -> list[DocumentPage]:
        stmt = (
            select(DocumentPage)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def replace_pages(self, document_id: uuid.UUID, pages: list[DocumentPage]) -> None:
        # Idempotent: a retried job overwrites whatever a previous attempt wrote.
        await self.session.execute(
            delete(DocumentPage).where(DocumentPage.document_id == document_id)
        )
        self.session.add_all(pages)
        await self.session.flush()

    async def chunks(self, document_id: uuid.UUID) -> list[DocumentChunk]:
        stmt = (
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def chunks_by_ids(
        self, principal: Principal, chunk_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, tuple[DocumentChunk, Document]]:
        """Load chunks AND re-check ownership in PostgreSQL (defence in depth over the vector
        filter); chunks of deleted or foreign documents are dropped."""
        if not chunk_ids:
            return {}
        docs = self.scoped(principal).subquery()
        stmt = (
            select(DocumentChunk, Document)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(DocumentChunk.id.in_(chunk_ids), Document.id.in_(select(docs.c.id)))
        )
        rows = await self.session.execute(stmt)
        return {c.id: (c, d) for c, d in rows.all()}

    async def replace_chunks(self, document_id: uuid.UUID, chunks: list[DocumentChunk]) -> None:
        await self.delete_chunks(document_id)
        self.session.add_all(chunks)
        await self.session.flush()

    async def delete_chunks(self, document_id: uuid.UUID) -> None:
        await self.session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        )

    async def mark_chunks_indexed(self, document_id: uuid.UUID, model: str, at: datetime) -> None:
        await self.session.execute(
            update(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .values(embedding_model=model, indexed_at=at)
        )

    async def ready_document_ids(self) -> list[uuid.UUID]:
        stmt = select(Document.id).where(
            Document.deleted_at.is_(None), Document.status == "READY", Document.chunk_count > 0
        )
        return list((await self.session.execute(stmt)).scalars())

    async def delete_pages(self, document_id: uuid.UUID) -> None:
        await self.session.execute(
            delete(DocumentPage).where(DocumentPage.document_id == document_id)
        )


class JobRepository(Repository[ProcessingJob]):
    model = ProcessingJob

    async def get(self, job_id: uuid.UUID) -> ProcessingJob | None:
        return await self.session.get(ProcessingJob, job_id)

    async def get_by_key(self, key: str) -> ProcessingJob | None:
        stmt = select(ProcessingJob).where(ProcessingJob.idempotency_key == key)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def claim(self, job_id: uuid.UUID, worker: str, stale_after: int) -> ProcessingJob | None:
        """Atomically take a job. Succeeds for queued jobs and for running jobs whose worker
        stopped heart-beating (crashed). Returns None if another worker owns it or it's done."""
        now = utcnow()
        stmt = (
            update(ProcessingJob)
            .where(
                ProcessingJob.id == job_id,
                or_(
                    ProcessingJob.status == JobStatus.QUEUED,
                    (ProcessingJob.status == JobStatus.RUNNING)
                    & (ProcessingJob.heartbeat_at < now - timedelta(seconds=stale_after)),
                ),
            )
            .values(
                status=JobStatus.RUNNING,
                attempts=ProcessingJob.attempts + 1,
                locked_by=worker,
                heartbeat_at=now,
                started_at=func.coalesce(ProcessingJob.started_at, now),
            )
            .returning(ProcessingJob)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def heartbeat(self, job_id: uuid.UUID) -> None:
        await self.session.execute(
            update(ProcessingJob).where(ProcessingJob.id == job_id).values(heartbeat_at=utcnow())
        )

    async def stale_queued(self, older_than: datetime, limit: int = 200) -> list[ProcessingJob]:
        stmt = (
            select(ProcessingJob)
            .where(
                ProcessingJob.status == JobStatus.QUEUED, ProcessingJob.dispatched_at < older_than
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def stale_running(self, older_than: datetime, limit: int = 200) -> list[ProcessingJob]:
        stmt = (
            select(ProcessingJob)
            .where(
                ProcessingJob.status == JobStatus.RUNNING, ProcessingJob.heartbeat_at < older_than
            )
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def list_recent(
        self, *, status: str | None, limit: int, offset: int
    ) -> list[ProcessingJob]:
        stmt = select(ProcessingJob)
        if status:
            stmt = stmt.where(ProcessingJob.status == status)
        stmt = stmt.order_by(ProcessingJob.updated_at.desc()).limit(limit).offset(offset)
        return list((await self.session.execute(stmt)).scalars())

    async def count_by_status(self) -> dict[str, int]:
        rows = await self.session.execute(
            select(ProcessingJob.status, func.count()).group_by(ProcessingJob.status)
        )
        return {status: int(n) for status, n in rows.all()}


class UsageRepository(Repository[UsageEvent]):
    model = UsageEvent

    async def record(
        self,
        owner_id: uuid.UUID,
        kind: str,
        quantity: int,
        *,
        resource_id: uuid.UUID | None = None,
        organization_id: uuid.UUID | None = None,
    ) -> None:
        self.session.add(
            UsageEvent(
                owner_id=owner_id,
                kind=kind,
                quantity=quantity,
                resource_id=resource_id,
                organization_id=organization_id,
            )
        )

    async def totals(self, since: datetime | None = None) -> dict[str, int]:
        stmt = select(UsageEvent.kind, func.sum(UsageEvent.quantity)).group_by(UsageEvent.kind)
        if since is not None:
            stmt = stmt.where(UsageEvent.created_at >= since)
        rows = await self.session.execute(stmt)
        return {kind: int(total or 0) for kind, total in rows.all()}


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
