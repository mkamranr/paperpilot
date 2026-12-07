"""Reports hub: everything the user can export, in one list. Files are rendered on demand
from the stored results (nothing extra is kept), so deleting a result removes its report."""

from typing import Literal

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.deps import CurrentPrincipal, DbSession
from app.models.chat import DocumentSummary
from app.models.comparison import Comparison
from app.models.document import Document
from app.models.extraction import Extraction
from app.repositories.base import OwnedRepository

router = APIRouter(prefix="/reports", tags=["reports"])
Kind = Literal["all", "comparison", "translation", "extraction", "summary"]


class _Cmp(OwnedRepository[Comparison]):
    model = Comparison


class _Ext(OwnedRepository[Extraction]):
    model = Extraction


@router.get("")
async def list_reports(
    principal: CurrentPrincipal,
    db: DbSession,
    kind: Kind = "all",
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    items: list[dict] = []
    if kind in ("all", "comparison", "translation"):
        crit = [Comparison.status == "complete"]
        if kind == "comparison":
            crit.append(Comparison.comparison_type != "translation")
        elif kind == "translation":
            crit.append(Comparison.comparison_type == "translation")
        stmt = _Cmp(db).scoped(principal, *crit).order_by(Comparison.created_at.desc()).limit(limit)
        for c in (await db.execute(stmt)).scalars():
            tr = c.comparison_type == "translation"
            base = f"/translation-verifications/{c.id}" if tr else f"/comparisons/{c.id}"
            items.append(
                {
                    "kind": "translation" if tr else "comparison",
                    "id": str(c.id),
                    "title": f"{c.document_a_name} {'→' if tr else '↔'} {c.document_b_name}",
                    "detail": {
                        "differences": (c.stats or {}).get("differences"),
                        "critical": ((c.stats or {}).get("by_severity") or {}).get("critical"),
                    },
                    "created_at": (c.completed_at or c.created_at).isoformat(),
                    "open": f"/{'translations' if tr else 'comparisons'}/{c.id}",
                    "exports": [
                        {"format": f, "url": f"{base}/export?format={f}"} for f in ("pdf", "docx")
                    ],
                }
            )
    if kind in ("all", "extraction"):
        stmt = (
            _Ext(db)
            .scoped(principal, Extraction.status == "complete")
            .order_by(Extraction.created_at.desc())
            .limit(limit)
        )
        for e in (await db.execute(stmt)).scalars():
            items.append(
                {
                    "kind": "extraction",
                    "id": str(e.id),
                    "title": e.document_name,
                    "detail": {"template": e.schema_name},
                    "created_at": (e.completed_at or e.created_at).isoformat(),
                    "open": f"/extractions/{e.id}",
                    "exports": [
                        {"format": f, "url": f"/extractions/{e.id}/export?format={f}"}
                        for f in ("json", "csv", "xlsx")
                    ],
                }
            )
    if kind in ("all", "summary"):
        stmt = (
            select(DocumentSummary, Document.filename)
            .join(Document, Document.id == DocumentSummary.document_id)
            .where(
                DocumentSummary.owner_id == principal.user_id,
                DocumentSummary.status == "complete",
                Document.deleted_at.is_(None),
            )
            .order_by(DocumentSummary.updated_at.desc())
            .limit(limit)
        )
        for s, filename in (await db.execute(stmt)).all():
            q = f"type={s.summary_type}&language={s.language}"
            items.append(
                {
                    "kind": "summary",
                    "id": str(s.id),
                    "title": filename,
                    "detail": {"type": s.summary_type, "language": s.language},
                    "created_at": s.updated_at.isoformat(),
                    "open": f"/documents/{s.document_id}?tab=summary",
                    "exports": [
                        {
                            "format": f,
                            "url": f"/documents/{s.document_id}/summary/export?{q}&format={f}",
                        }
                        for f in ("pdf", "docx")
                    ],
                }
            )
    items.sort(key=lambda x: x["created_at"], reverse=True)
    return items[:limit]
