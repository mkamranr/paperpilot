"""Document use cases for the API: upload, list, read, rename, retry and delete.

Jobs are created inside the request transaction; their ids are collected in `to_dispatch` and
sent to the queue by the caller only after commit (see app.workers.dispatch).
"""

import hashlib
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import (
    AppError,
    ConflictError,
    MalwareDetectedError,
    ScannerUnavailableError,
)
from app.core.logging import get_logger
from app.core.principal import Principal
from app.core.security import utcnow
from app.document_processing.validation import (
    FileTooLargeError,
    sanitize_filename,
    validate_file,
)
from app.models.document import (
    Document,
    DocumentStatus,
    JobType,
    ProcessingJob,
)
from app.repositories.documents import DocumentRepository, JobRepository, UsageRepository
from app.schemas.document import DocumentUpdate, UploadError
from app.security.scanner import SCANS, ScanError, get_scanner
from app.services.audit_service import AuditAction, AuditService
from app.services.quota_service import QuotaService
from app.storage import ObjectStorage, StorageError, get_storage

log = get_logger(__name__)


class DuplicateDocumentError(ConflictError):
    code = "duplicate"
    message = "You have already uploaded this file."

    def __init__(self, message: str | None = None, existing_id: uuid.UUID | None = None) -> None:
        super().__init__(message)
        self.existing_id = existing_id


class ProcessingLimitError(AppError):
    status_code = 429
    code = "processing_limit"
    message = "Too many documents are processing. Wait for some to finish and try again."


@dataclass
class IncomingFile:
    filename: str | None
    stream: BinaryIO


@dataclass
class UploadOutcome:
    documents: list[Document] = field(default_factory=list)
    errors: list[UploadError] = field(default_factory=list)


class DocumentService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings | None = None,
        storage: ObjectStorage | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.storage = storage or get_storage()
        self.docs = DocumentRepository(session)
        self.jobs = JobRepository(session)
        self.usage = UsageRepository(session)
        self.audit = AuditService(session)
        self.to_dispatch: list[tuple[str, uuid.UUID]] = []

    # ------------------------------------------------------------------ upload
    async def upload(self, principal: Principal, files: list[IncomingFile]) -> UploadOutcome:
        if not files:
            raise AppError("No files were provided.", code="no_files")
        if len(files) > self.settings.max_files_per_upload:
            raise AppError(
                f"Upload at most {self.settings.max_files_per_upload} files at a time.",
                code="too_many_files",
            )
        outcome = UploadOutcome()
        in_progress = await self.docs.count_in_progress(principal)
        for incoming in files:
            name = sanitize_filename(incoming.filename)
            try:
                if in_progress >= self.settings.max_concurrent_processing_per_user:
                    raise ProcessingLimitError()
                doc = await self._upload_one(principal, incoming, name)
                outcome.documents.append(doc)
                in_progress += 1
            except DuplicateDocumentError as exc:
                outcome.errors.append(
                    UploadError(
                        filename=name,
                        code=exc.code,
                        message=exc.message,
                        existing_document_id=exc.existing_id,
                    )
                )
            except AppError as exc:
                outcome.errors.append(
                    UploadError(filename=name, code=exc.code, message=exc.message)
                )
        return outcome

    async def _scan(self, principal: Principal, path: Path, name: str) -> None:
        scanner = get_scanner()
        try:
            signature = await scanner.scan(path)
        except ScanError as exc:
            SCANS.labels("error").inc()
            log.error("malware_scan_failed", scanner=scanner.name, error=str(exc)[:200])
            if self.settings.malware_scan_fail_closed:
                raise ScannerUnavailableError(
                    "The file couldn't be checked for malware right now. Please try again later."
                ) from exc
            return
        if signature is None:
            SCANS.labels("clean" if scanner.name != "none" else "skipped").inc()
            return
        SCANS.labels("infected").inc()
        await self.audit.record(
            AuditAction.MALWARE_DETECTED,
            actor_id=principal.user_id,
            resource_type="upload",
            metadata={"signature": signature[:120], "scanner": scanner.name},
        )
        raise MalwareDetectedError("This file was rejected: the malware scanner flagged it.")

    async def _upload_one(
        self, principal: Principal, incoming: IncomingFile, name: str
    ) -> Document:
        max_bytes = self.settings.max_upload_size_mb * 1024 * 1024
        with tempfile.TemporaryDirectory(prefix="pp-upload-") as tmpdir:
            tmp = Path(tmpdir) / "upload"
            checksum, size = _copy_with_limit(incoming.stream, tmp, max_bytes)
            kind = validate_file(tmp, name)
            quotas = QuotaService(self.session)
            await quotas.check(principal.user_id, "documents", 1)
            await quotas.check(principal.user_id, "storage_mb", size / 1024 / 1024)
            await quotas.check(principal.user_id, "pages_per_month")
            await self._scan(principal, tmp, name)

            existing = await self.docs.find_duplicate(principal, checksum)
            if existing is not None:
                raise DuplicateDocumentError(
                    f'You already uploaded this file as "{existing.filename}".', existing.id
                )

            doc_id = uuid.uuid4()
            key = f"documents/{principal.user_id}/{doc_id}/original"
            try:
                await self.storage.put_file(key, tmp, kind.mime_type)
            except StorageError as exc:
                log.error("upload_storage_failed", document_id=str(doc_id))
                raise AppError(
                    "The file could not be stored. Please try again.", code="storage_unavailable"
                ) from exc

        doc = Document(
            id=doc_id,
            owner_id=principal.user_id,
            organization_id=principal.organization_id,
            filename=name,
            stored_filename=str(doc_id),
            mime_type=kind.mime_type,
            file_type=kind.file_type,
            file_size=size,
            checksum=checksum,
            storage_backend=self.storage.name,
            storage_key=key,
            status=DocumentStatus.QUEUED,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(doc)
                await self.session.flush()
        except IntegrityError as exc:  # same file uploaded concurrently
            await self.storage.delete(key)
            raise DuplicateDocumentError() from exc

        await self._create_job(JobType.PROCESS_DOCUMENT, doc, f"process:{doc.id}:1")
        await self.usage.record(principal.user_id, "upload_bytes", size, resource_id=doc.id)
        await self.usage.record(principal.user_id, "documents_uploaded", 1, resource_id=doc.id)
        await self.audit.record(
            AuditAction.DOCUMENT_UPLOADED,
            actor_id=principal.user_id,
            resource_type="document",
            resource_id=doc.id,
            metadata={"file_type": kind.file_type, "size": size},
        )
        return doc

    async def _create_job(self, job_type: JobType, doc: Document, key: str) -> ProcessingJob:
        job = await self.jobs.get_by_key(key)
        if job is None:
            job = ProcessingJob(
                job_type=job_type,
                owner_id=doc.owner_id,
                document_id=doc.id,
                idempotency_key=key,
                max_attempts=self.settings.job_max_attempts,
                dispatched_at=utcnow(),
            )
            await self.jobs.add(job)
        self.to_dispatch.append((job_type, job.id))
        return job

    # ------------------------------------------------------------------ read / update
    async def list(self, principal: Principal, **filters: object) -> tuple[list[Document], int]:
        return await self.docs.search(principal, **filters)  # type: ignore[arg-type]

    async def get(self, principal: Principal, document_id: uuid.UUID) -> Document:
        return await self.docs.get_for(principal, document_id)

    async def pages(self, principal: Principal, document_id: uuid.UUID):  # type: ignore[no-untyped-def]
        doc = await self.docs.get_for(principal, document_id)
        return await self.docs.pages(doc.id)

    async def update(
        self, principal: Principal, document_id: uuid.UUID, data: DocumentUpdate
    ) -> Document:
        doc = await self.docs.get_for(principal, document_id)
        changes = data.model_dump(exclude_unset=True)
        for k, v in changes.items():
            setattr(doc, k, v)
        await self.audit.record(
            AuditAction.DOCUMENT_UPDATED,
            actor_id=principal.user_id,
            resource_type="document",
            resource_id=doc.id,
            metadata={"fields": sorted(changes)},
        )
        return doc

    # ------------------------------------------------------------------ retry / delete
    async def retry(self, principal: Principal, document_id: uuid.UUID) -> Document:
        doc = await self.docs.get_for(principal, document_id)
        if doc.status != DocumentStatus.FAILED:
            raise ConflictError("Only failed documents can be retried.", code="not_failed")
        attempt = await self._next_attempt_number(doc.id)
        doc.status = DocumentStatus.QUEUED
        doc.processing_error = None
        await self._create_job(JobType.PROCESS_DOCUMENT, doc, f"process:{doc.id}:{attempt}")
        return doc

    async def _next_attempt_number(self, document_id: uuid.UUID) -> int:
        n = 1
        while await self.jobs.get_by_key(f"process:{document_id}:{n}") is not None:
            n += 1
        return n

    async def delete(self, principal: Principal, document_id: uuid.UUID) -> None:
        doc = await self.docs.get_for(principal, document_id)
        await self.mark_for_deletion(doc)
        await self.audit.record(
            AuditAction.DOCUMENT_DELETED,
            actor_id=principal.user_id,
            resource_type="document",
            resource_id=doc.id,
        )

    async def mark_for_deletion(self, doc: Document) -> None:
        """Hide immediately; the worker removes the file, pages (and vectors from M3)."""
        doc.deleted_at = utcnow()
        doc.status = DocumentStatus.DELETING
        await self._create_job(JobType.DELETE_DOCUMENT, doc, f"delete:{doc.id}")

    async def delete_all_for_owner(self, owner_id: uuid.UUID) -> int:
        ids = await self.docs.list_active_ids_for_owner(owner_id)
        for doc_id in ids:
            doc = await self.docs.get_for_update(doc_id)
            if doc is not None:
                await self.mark_for_deletion(doc)
        return len(ids)

    def dispatch_pending(self) -> None:
        from app.workers.dispatch import get_dispatcher

        dispatcher = get_dispatcher()
        for job_type, job_id in self.to_dispatch:
            dispatcher.dispatch(job_type, job_id)
        self.to_dispatch.clear()


def _copy_with_limit(src: BinaryIO, dest: Path, max_bytes: int) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with dest.open("wb") as out:
        while chunk := src.read(1024 * 1024):
            size += len(chunk)
            if size > max_bytes:
                raise FileTooLargeError(f"The file is larger than {max_bytes // (1024 * 1024)} MB.")
            digest.update(chunk)
            out.write(chunk)
    return digest.hexdigest(), size
