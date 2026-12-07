"""Configurable retention (spec §11.4). Off by default; an admin sets the number of days.

Documents older than `document_days` go through the normal deletion workflow (file, pages,
chunks, vectors, comparisons, extractions, summaries). Audit events older than
`audit_log_days` are removed. A daily scheduled job runs the sweep; it is idempotent."""

from datetime import timedelta

from prometheus_client import Counter
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import utcnow
from app.models.audit import AuditLog
from app.models.document import Document
from app.models.settings import SystemSetting
from app.services.audit_service import AuditAction, AuditService
from app.services.document_service import DocumentService

DELETED = Counter("paperpilot_retention_deleted_total", "Items removed by retention", ["kind"])
KEYS = ("document_days", "audit_log_days")
BATCH = 500


def clean_retention(values: dict) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for k, v in values.items():
        if k not in KEYS:
            raise ValueError(f"Unknown retention setting {k!r}")
        if v in (None, 0):
            out[k] = None
        elif isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 36500:
            out[k] = v
        else:
            raise ValueError(f"{k} must be between 1 and 36500 days, or empty for no limit")
    if out.get("audit_log_days") is not None and out["audit_log_days"] < 30:
        raise ValueError("Keep audit events for at least 30 days")
    return out


async def get_retention(session: AsyncSession) -> dict[str, int | None]:
    row = await session.get(SystemSetting, "retention")
    base: dict[str, int | None] = {k: None for k in KEYS}
    return {**base, **(row.value if row else {})}


async def sweep(session: AsyncSession) -> tuple[dict[str, int], DocumentService]:
    """One pass; returns counts and the service holding the deletion jobs to dispatch after
    the caller commits."""
    cfg = await get_retention(session)
    result = {"documents": 0, "audit_logs": 0}
    service = DocumentService(session)
    if cfg["document_days"]:
        cutoff = utcnow() - timedelta(days=cfg["document_days"])
        docs = (
            (
                await session.execute(
                    select(Document)
                    .where(Document.deleted_at.is_(None), Document.created_at < cutoff)
                    .limit(BATCH)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        for doc in docs:
            await service.mark_for_deletion(doc)
        result["documents"] = len(docs)
        if docs:
            await AuditService(session).record(
                AuditAction.RETENTION_DELETED,
                actor_id=None,
                resource_type="document",
                metadata={"count": len(docs), "older_than_days": cfg["document_days"]},
            )
    if cfg["audit_log_days"]:
        cutoff = utcnow() - timedelta(days=cfg["audit_log_days"])
        res = await session.execute(delete(AuditLog).where(AuditLog.created_at < cutoff))
        result["audit_logs"] = res.rowcount or 0
    DELETED.labels("document").inc(result["documents"])
    DELETED.labels("audit_log").inc(result["audit_logs"])
    return result, service
