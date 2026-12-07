"""Translation verification API (spec §9.6). Stored as comparisons with
comparison_type="translation": document A is the source, B the translation."""

import asyncio
import re
import uuid
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel

from app.api.deps import CurrentPrincipal, DbSession, limit_exports
from app.api.v1.comparisons import ComparisonOut, DifferenceOut, _diff, _out
from app.core.errors import ConflictError, NotFoundError
from app.reports.translation_report import render_docx, render_pdf
from app.repositories.users import UserRepository
from app.services.audit_service import AuditAction, AuditService
from app.services.comparison_service import ComparisonService

router = APIRouter(prefix="/translation-verifications", tags=["translation"])

# UI filters from spec §5.3 E
FILTERS = {
    "critical": None,
    "numeric": {"numeric", "date", "currency"},
    "missing": {"omission", "partial_omission"},
    "meaning": {"obligation", "negation", "meaning", "addition"},
    "needs_review": {"needs_review"},
}


class TranslationCreate(BaseModel):
    source_document_id: uuid.UUID
    translation_document_id: uuid.UUID


async def _get(service: ComparisonService, principal, tid: uuid.UUID):  # type: ignore[no-untyped-def]
    cmp = await service.get(principal, tid)
    if cmp.comparison_type != "translation":
        raise NotFoundError()
    return cmp


@router.post("", response_model=ComparisonOut, status_code=status.HTTP_202_ACCEPTED)
async def create(
    body: TranslationCreate, principal: CurrentPrincipal, db: DbSession
) -> ComparisonOut:
    user = await UserRepository(db).get_by_id(principal.user_id)
    service = ComparisonService(db)
    cmp = await service.create_translation(
        principal,
        body.source_document_id,
        body.translation_document_id,
        user.preferred_language if user else "en",
    )
    await db.commit()
    service.dispatch_pending()
    return _out(cmp)


@router.get("", response_model=list[ComparisonOut])
async def list_verifications(
    principal: CurrentPrincipal,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[ComparisonOut]:
    rows = await ComparisonService(db).list_for(principal, limit, offset, translations=True)
    return [_out(c) for c in rows]


@router.get("/{verification_id}", response_model=ComparisonOut)
async def get(
    verification_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> ComparisonOut:
    return _out(await _get(ComparisonService(db), principal, verification_id))


@router.get("/{verification_id}/differences", response_model=list[DifferenceOut])
async def differences(
    verification_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    filter: Literal["all", "critical", "numeric", "missing", "meaning", "needs_review"] = "all",
) -> list[DifferenceOut]:
    service = ComparisonService(db)
    await _get(service, principal, verification_id)
    rows = await service.differences(principal, verification_id)
    if filter == "critical":
        rows = [d for d in rows if d.severity == "critical"]
    elif filter == "needs_review":
        rows = [
            d
            for d in rows
            if d.review_recommended or (d.metadata_ or {}).get("mismatch_type") == "needs_review"
        ]
    elif filter != "all":
        wanted = FILTERS[filter] or set()
        rows = [d for d in rows if set((d.metadata_ or {}).get("types", [])) & wanted]
    return [_diff(d) for d in rows]


@router.get("/{verification_id}/alignment")
async def alignment(
    verification_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict:
    """Rows of {source, translation, d, score}; a side may merge 1-2 units or be null."""
    cmp = await _get(ComparisonService(db), principal, verification_id)
    data = cmp.alignment or {}
    src, tgt = data.get("a", []), data.get("b", [])

    def merged(units: list[dict], idx: list[int]) -> dict | None:
        if not idx:
            return None
        parts = [units[i] for i in idx]
        return {
            "text": " ".join(p["text"] for p in parts),
            "page": parts[0]["page"],
            "bboxes": [p["bbox"] for p in parts if p.get("bbox")],
        }

    rows = data.get("rows", [])
    return {
        "total": len(rows),
        "source_language": (cmp.stats or {}).get("source_language"),
        "target_language": (cmp.stats or {}).get("target_language"),
        "rows": [
            {
                "source": merged(src, r["src"]),
                "translation": merged(tgt, r["tgt"]),
                "d": r["d"],
                "score": r["score"],
            }
            for r in rows[offset : offset + limit]
        ],
    }


@router.get("/{verification_id}/export", dependencies=[Depends(limit_exports)])
async def export(
    verification_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    format: Literal["pdf", "docx"] = "pdf",
) -> Response:
    service = ComparisonService(db)
    cmp = await _get(service, principal, verification_id)
    if cmp.status != "complete":
        raise ConflictError("The verification hasn't finished yet.", code="not_complete")
    diffs = await service.differences(principal, verification_id)
    content = await asyncio.to_thread(render_pdf if format == "pdf" else render_docx, cmp, diffs)
    await AuditService(db).record(
        AuditAction.REPORT_EXPORTED,
        actor_id=principal.user_id,
        resource_type="translation",
        resource_id=cmp.id,
        metadata={"format": format},
    )
    stem = re.sub(r"[^\w\-]+", "_", f"translation_check_{cmp.document_b_name}", flags=re.UNICODE)[
        :120
    ]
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


@router.delete("/{verification_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete(
    verification_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> Response:
    service = ComparisonService(db)
    await _get(service, principal, verification_id)
    await service.delete(principal, verification_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
