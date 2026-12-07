import uuid
from datetime import datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.deps import CurrentPrincipal, DbSession, limit_exports
from app.core import rate_limit
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, NotFoundError
from app.document_processing.validation import FileTooLargeError
from app.schemas.document import (
    DocumentList,
    DocumentOut,
    DocumentStatusOut,
    DocumentUpdate,
    PageOut,
    UploadResult,
)
from app.services.audit_service import AuditAction, AuditService
from app.services.document_service import DocumentService, IncomingFile
from app.services.summary_service import SummaryService
from app.storage import ObjectNotFoundError, StorageError

router = APIRouter(prefix="/documents", tags=["documents"])

# File types the browser may render inline in the viewer. Everything else downloads.
_INLINE_OK = {"pdf", "png", "jpeg", "txt"}


@router.post("/upload", response_model=UploadResult, status_code=status.HTTP_201_CREATED)
async def upload(
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
    files: list[UploadFile] = File(..., description="One or more files"),
) -> UploadResult:
    s = get_settings()
    await rate_limit.enforce(f"upload:{principal.user_id}", s.rate_limit_upload_per_minute)
    declared = int(request.headers.get("content-length") or 0)
    if declared > s.max_files_per_upload * s.max_upload_size_mb * 1024 * 1024 + 1024 * 1024:
        raise FileTooLargeError("The upload is too large.")
    service = DocumentService(db)
    outcome = await service.upload(principal, [IncomingFile(f.filename, f.file) for f in files])
    await db.commit()
    service.dispatch_pending()  # only after the jobs are visible to workers
    if not outcome.documents and outcome.errors:
        # Nothing was accepted: surface the first error as the HTTP status.
        first = outcome.errors[0]
        raise _error_from(
            first.code, first.message, [e.model_dump(mode="json") for e in outcome.errors]
        )
    return UploadResult(
        documents=[DocumentOut.model_validate(d) for d in outcome.documents],
        errors=outcome.errors,
    )


class _UploadRejected(AppError):
    def __init__(self, code: str, message: str, status_code: int, details: list[dict]) -> None:
        super().__init__(message, code=code, details=details)
        self.status_code = status_code


def _error_from(code: str, message: str, details: list[dict]) -> AppError:
    status_for = {
        "duplicate": 409,
        "file_too_large": 413,
        "unsupported_file": 415,
        "processing_limit": 429,
        "storage_unavailable": 503,
        "quota_exceeded": 429,
        "malware_detected": 422,
        "scanner_unavailable": 503,
    }
    return _UploadRejected(code, message, status_for.get(code, 422), details)


@router.get("", response_model=DocumentList)
async def list_documents(
    principal: CurrentPrincipal,
    db: DbSession,
    q: str | None = Query(default=None, max_length=200),
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> DocumentList:
    items, total = await DocumentService(db).list(
        principal, limit=limit, offset=offset, status=status_filter, q=q
    )
    return DocumentList(
        items=[DocumentOut.model_validate(d) for d in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(
    document_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> DocumentOut:
    return DocumentOut.model_validate(await DocumentService(db).get(principal, document_id))


@router.patch("/{document_id}", response_model=DocumentOut)
async def update_document(
    document_id: uuid.UUID, body: DocumentUpdate, principal: CurrentPrincipal, db: DbSession
) -> DocumentOut:
    return DocumentOut.model_validate(
        await DocumentService(db).update(principal, document_id, body)
    )


@router.get("/{document_id}/status", response_model=DocumentStatusOut)
async def document_status(
    document_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> DocumentStatusOut:
    return DocumentStatusOut.model_validate(await DocumentService(db).get(principal, document_id))


@router.get("/{document_id}/pages", response_model=list[PageOut])
async def document_pages(
    document_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> list[PageOut]:
    pages = await DocumentService(db).pages(principal, document_id)
    low = get_settings().ocr_low_confidence
    return [
        PageOut.model_validate(p).model_copy(
            update={
                "blocks": (p.metadata_ or {}).get("blocks", []),
                "low_confidence": p.ocr_confidence is not None and p.ocr_confidence < low,
            }
        )
        for p in pages
    ]


@router.get("/{document_id}/download")
async def download(
    document_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    disposition: Literal["attachment", "inline"] = "attachment",
) -> StreamingResponse:
    service = DocumentService(db)
    doc = await service.get(principal, document_id)
    try:
        size = await service.storage.size(doc.storage_key)
    except ObjectNotFoundError as exc:
        raise NotFoundError("The original file is no longer available.") from exc
    except StorageError as exc:
        raise AppError("Storage is unavailable.", code="storage_unavailable") from exc
    await AuditService(db).record(
        AuditAction.DOCUMENT_DOWNLOADED,
        actor_id=principal.user_id,
        resource_type="document",
        resource_id=doc.id,
    )
    await db.commit()

    if disposition == "inline" and doc.file_type not in _INLINE_OK:
        disposition = "attachment"
    media_type = "text/plain; charset=utf-8" if doc.file_type == "txt" else doc.mime_type
    ascii_name = doc.filename.encode("ascii", "replace").decode().replace('"', "_")
    headers = {
        "Content-Disposition": (
            f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(doc.filename)}"
        ),
        "Content-Length": str(size),
        "X-Content-Type-Options": "nosniff",
        # Even if a file contains active content, it can't run with the app's origin.
        "Content-Security-Policy": (
            "sandbox; default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
        ),
        "Cache-Control": "private, no-store",
    }
    return StreamingResponse(
        service.storage.stream(doc.storage_key), media_type=media_type, headers=headers
    )


@router.post("/{document_id}/retry", response_model=DocumentOut)
async def retry(document_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> DocumentOut:
    service = DocumentService(db)
    doc = await service.retry(principal, document_id)
    await db.commit()
    service.dispatch_pending()
    return DocumentOut.model_validate(doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> Response:
    service = DocumentService(db)
    await service.delete(principal, document_id)
    await db.commit()
    service.dispatch_pending()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class SummaryRequest(BaseModel):
    type: Literal["quick", "detailed", "executive"] = "quick"
    language: Literal["en", "ar"] | None = None  # default: the document's language


class SummaryOut(BaseModel):
    document_id: uuid.UUID
    type: str
    language: str
    status: str  # queued | running | complete | empty | failed
    content: str | None
    citations: list[dict]
    segments: list[dict]
    error: str | None
    model_name: str | None
    prompt_version: str | None
    updated_at: datetime


def _summary_out(s) -> SummaryOut:  # type: ignore[no-untyped-def]
    return SummaryOut(
        document_id=s.document_id,
        type=s.summary_type,
        language=s.language,
        status=s.status,
        content=s.content,
        citations=s.citations,
        segments=(s.metadata_ or {}).get("segments", []),
        error=s.error,
        model_name=s.model_name,
        prompt_version=s.prompt_version,
        updated_at=s.updated_at,
    )


@router.post("/{document_id}/summarize", response_model=SummaryOut, status_code=202)
async def summarize(
    document_id: uuid.UUID, body: SummaryRequest, principal: CurrentPrincipal, db: DbSession
) -> SummaryOut:
    service = SummaryService(db)
    doc = await service.docs.get_for(principal, document_id)
    language = body.language or ("ar" if doc.language == "ar" else "en")
    summary = await service.request(principal, document_id, body.type, language)
    await db.commit()
    service.dispatch_pending()
    return _summary_out(summary)


@router.get("/{document_id}/summary", response_model=SummaryOut)
async def get_summary(
    document_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    type: Literal["quick", "detailed", "executive"] = "quick",
    language: Literal["en", "ar"] | None = None,
) -> SummaryOut:
    service = SummaryService(db)
    doc = await service.docs.get_for(principal, document_id)
    lang = language or ("ar" if doc.language == "ar" else "en")
    return _summary_out(await service.get(principal, document_id, type, lang))


@router.get("/{document_id}/summary/export", dependencies=[Depends(limit_exports)])
async def export_summary(
    document_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    type: Literal["quick", "detailed", "executive"] = "quick",
    language: Literal["en", "ar"] | None = None,
    format: Literal["pdf", "docx"] = "pdf",
) -> Response:
    import asyncio
    import re

    from app.reports.summary_report import render_docx, render_pdf

    service = SummaryService(db)
    doc = await service.docs.get_for(principal, document_id)
    lang = language or ("ar" if doc.language == "ar" else "en")
    summary = await service.get(principal, document_id, type, lang)
    if summary.status != "complete":
        raise ConflictError("The summary isn't ready.", code="not_complete")
    render = render_pdf if format == "pdf" else render_docx
    content = await asyncio.to_thread(render, summary, doc.filename)
    await AuditService(db).record(
        AuditAction.REPORT_EXPORTED,
        actor_id=principal.user_id,
        resource_type="summary",
        resource_id=summary.id,
        metadata={"format": format},
    )
    await db.commit()
    stem = re.sub(r"[^\w\-]+", "_", f"summary_{type}_{doc.filename}", flags=re.UNICODE)[:120]
    ascii_name = stem.encode("ascii", "replace").decode().replace("?", "_")
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}.{format}"; '
            f"filename*=UTF-8''{quote(stem)}.{format}",
            "Cache-Control": "private, no-store",
        },
    )
