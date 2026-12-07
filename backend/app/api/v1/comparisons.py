import asyncio
import re
import uuid
from datetime import datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field

from app.api.deps import CurrentPrincipal, DbSession, limit_exports
from app.core.errors import ConflictError
from app.reports.comparison_report import render_docx, render_pdf
from app.services.audit_service import AuditAction, AuditService
from app.services.comparison_service import ComparisonService

router = APIRouter(prefix="/comparisons", tags=["comparison"])

Severity = Literal["informational", "low", "medium", "high", "critical"]


class ComparisonOptions(BaseModel):
    detect_numeric_changes: bool = True
    detect_missing_clauses: bool = True
    detect_obligation_changes: bool = True


class ComparisonCreate(BaseModel):
    document_a_id: uuid.UUID
    document_b_id: uuid.UUID
    comparison_type: Literal["version", "contract", "text", "semantic", "financial"] = "contract"
    options: ComparisonOptions = Field(default_factory=ComparisonOptions)


class ComparisonOut(BaseModel):
    id: uuid.UUID
    document_a_id: uuid.UUID | None
    document_b_id: uuid.UUID | None
    document_a_name: str
    document_b_name: str
    comparison_type: str
    status: str
    progress: dict
    summary: str | None
    stats: dict
    error: str | None
    severity_policy: str | None
    model_name: str | None
    prompt_version: str | None = None
    created_at: datetime
    completed_at: datetime | None


class DifferenceOut(BaseModel):
    id: uuid.UUID
    number: int
    category: str
    severity: str
    original_text: str | None
    revised_text: str | None
    explanation: str
    original_page: int | None
    revised_page: int | None
    confidence: float
    review_recommended: bool
    metadata: dict


def _out(c) -> ComparisonOut:  # type: ignore[no-untyped-def]
    return ComparisonOut.model_validate(c, from_attributes=True)


def _diff(d) -> DifferenceOut:  # type: ignore[no-untyped-def]
    return DifferenceOut(
        id=d.id,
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
        metadata=d.metadata_,
    )


@router.post("", response_model=ComparisonOut, status_code=status.HTTP_202_ACCEPTED)
async def create(
    body: ComparisonCreate, principal: CurrentPrincipal, db: DbSession
) -> ComparisonOut:
    service = ComparisonService(db)
    cmp = await service.create(
        principal,
        body.document_a_id,
        body.document_b_id,
        body.comparison_type,
        body.options.model_dump(),
    )
    await db.commit()
    service.dispatch_pending()
    return _out(cmp)


@router.get("", response_model=list[ComparisonOut])
async def list_comparisons(
    principal: CurrentPrincipal,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[ComparisonOut]:
    return [_out(c) for c in await ComparisonService(db).list_for(principal, limit, offset)]


@router.get("/{comparison_id}", response_model=ComparisonOut)
async def get(
    comparison_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> ComparisonOut:
    return _out(await ComparisonService(db).get(principal, comparison_id))


@router.get("/{comparison_id}/differences", response_model=list[DifferenceOut])
async def differences(
    comparison_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    severity: list[Severity] | None = Query(default=None),
    category: list[str] | None = Query(default=None),
    min_severity: Severity | None = None,
    include_unchanged: bool = False,
) -> list[DifferenceOut]:
    rows = await ComparisonService(db).differences(
        principal,
        comparison_id,
        severity=severity,
        category=category,
        min_severity=min_severity,
        include_unchanged=include_unchanged,
    )
    return [_diff(d) for d in rows]


@router.get("/{comparison_id}/alignment")
async def alignment(
    comparison_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict:
    """Side-by-side rows: {a: {text, page, bbox, section} | null, b: … | null, d: diff no}."""
    cmp = await ComparisonService(db).get(principal, comparison_id)
    data = cmp.alignment or {}
    rows = data.get("rows", [])
    units_a, units_b = data.get("a", []), data.get("b", [])
    page = rows[offset : offset + limit]
    return {
        "total": len(rows),
        "offset": offset,
        "rows": [
            {
                "a": units_a[r["a"]] if r["a"] is not None else None,
                "b": units_b[r["b"]] if r["b"] is not None else None,
                "d": r["d"],
            }
            for r in page
        ],
    }


@router.get("/{comparison_id}/export", dependencies=[Depends(limit_exports)])
async def export(
    comparison_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    format: Literal["pdf", "docx"] = "pdf",
) -> Response:
    service = ComparisonService(db)
    cmp = await service.get(principal, comparison_id)
    if cmp.status != "complete":
        raise ConflictError("The comparison hasn't finished yet.", code="not_complete")
    diffs = await service.differences(principal, comparison_id)
    renderer = render_pdf if format == "pdf" else render_docx
    content = await asyncio.to_thread(renderer, cmp, diffs)
    await AuditService(db).record(
        AuditAction.REPORT_EXPORTED,
        actor_id=principal.user_id,
        resource_type="comparison",
        resource_id=cmp.id,
        metadata={"format": format},
    )
    stem = re.sub(
        r"[^\w\-]+",
        "_",
        f"comparison_{cmp.document_a_name}_vs_{cmp.document_b_name}",
        flags=re.UNICODE,
    )[:120]
    media = (
        "application/pdf"
        if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    ascii_name = stem.encode("ascii", "replace").decode().replace("?", "_")
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}.{format}"; '
            f"filename*=UTF-8''{quote(stem)}.{format}",
            "Cache-Control": "private, no-store",
        },
    )


@router.delete("/{comparison_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete(comparison_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> Response:
    await ComparisonService(db).delete(principal, comparison_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
