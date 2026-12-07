"""Usage quotas (spec §12.3), enforced at the service layer.

Limits come from, in order: the user's override (user_quotas) → the admin's workspace defaults
(system_settings "quota_defaults") → environment defaults (QUOTA_*). 0/None = unlimited.
Usage is measured from the documents table and the usage_events ledger."""

import uuid
from datetime import UTC, datetime

from prometheus_client import Counter
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import QuotaExceededError
from app.models.document import Document, UsageEvent
from app.models.settings import SystemSetting, UserQuota

LIMITS = ("storage_mb", "documents", "pages_per_month", "ai_requests_per_day")
# usage_events kinds that count as one AI request each
AI_KINDS = (
    "chat_questions",
    "summaries",
    "comparisons",
    "translation_verifications",
    "extractions",
)
REJECTIONS = Counter("paperpilot_quota_rejections_total", "Requests refused by quota", ["limit"])
MESSAGES = {
    "storage_mb": "Storage limit reached ({used} of {limit} MB). Delete documents to free space.",
    "documents": "Document limit reached ({used} of {limit}).",
    "pages_per_month": "Monthly page limit reached ({used} of {limit} pages).",
    "ai_requests_per_day": "Daily AI request limit reached ({used} of {limit}). "
    "It resets at midnight UTC.",
}


def env_defaults() -> dict[str, int | None]:
    s = get_settings()
    raw = {
        "storage_mb": s.quota_storage_mb,
        "documents": s.quota_documents,
        "pages_per_month": s.quota_pages_per_month,
        "ai_requests_per_day": s.quota_ai_requests_per_day,
    }
    return {k: (v or None) for k, v in raw.items()}


def clean_limits(values: dict) -> dict[str, int | None]:
    """Validates admin input: known keys only, non-negative ints; 0/None → unlimited."""
    out: dict[str, int | None] = {}
    for k, v in values.items():
        if k not in LIMITS:
            raise ValueError(f"Unknown limit {k!r}")
        if v is None or v == 0:
            out[k] = None
        elif isinstance(v, int) and not isinstance(v, bool) and v > 0:
            out[k] = v
        else:
            raise ValueError(f"{k} must be a positive whole number, 0 or null")
    return out


class QuotaService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def defaults(self) -> dict[str, int | None]:
        row = await self.session.get(SystemSetting, "quota_defaults")
        return {**env_defaults(), **(row.value if row else {})}

    async def override(self, user_id: uuid.UUID) -> dict:
        row = await self.session.get(UserQuota, user_id)
        return dict(row.limits) if row else {}

    async def limits(self, user_id: uuid.UUID) -> dict[str, int | None]:
        return {**(await self.defaults()), **(await self.override(user_id))}

    async def usage(self, user_id: uuid.UUID) -> dict[str, int]:
        now = datetime.now(UTC)
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        docs = (
            await self.session.execute(
                select(func.count(), func.coalesce(func.sum(Document.file_size), 0)).where(
                    Document.owner_id == user_id, Document.deleted_at.is_(None)
                )
            )
        ).one()

        async def events(kinds: tuple[str, ...], since: datetime, total: bool) -> int:
            col = func.coalesce(func.sum(UsageEvent.quantity), 0) if total else func.count()
            stmt = select(col).where(
                UsageEvent.owner_id == user_id,
                UsageEvent.kind.in_(kinds),
                UsageEvent.created_at >= since,
            )
            return int((await self.session.execute(stmt)).scalar_one())

        return {
            "storage_mb": round(int(docs[1]) / 1024 / 1024, 1),
            "documents": int(docs[0]),
            "pages_per_month": await events(("pages_processed",), month, True),
            "ai_requests_per_day": await events(AI_KINDS, day, False),
        }

    async def status(self, user_id: uuid.UUID) -> dict:
        limits, used = await self.limits(user_id), await self.usage(user_id)
        return {k: {"used": used[k], "limit": limits.get(k)} for k in LIMITS}

    async def check(self, user_id: uuid.UUID, limit: str, adding: float = 1) -> None:
        """Raises QuotaExceededError if `adding` more would pass the limit."""
        cap = (await self.limits(user_id)).get(limit)
        if not cap:
            return
        used = (await self.usage(user_id))[limit]
        # Pages are only known after processing: refuse new uploads once the month is used up.
        over = used >= cap if limit == "pages_per_month" else used + adding > cap
        if over:
            REJECTIONS.labels(limit).inc()
            shown = used if limit != "storage_mb" else round(used)
            raise QuotaExceededError(
                MESSAGES[limit].format(used=shown, limit=cap),
                details={"limit": limit, "used": used, "max": cap},
            )

    async def check_ai(self, user_id: uuid.UUID) -> None:
        await self.check(user_id, "ai_requests_per_day")


async def guard_ai(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Per-minute rate limit + daily AI quota, for every request that starts AI work."""
    from app.core import rate_limit

    await rate_limit.enforce(f"ai:{user_id}", get_settings().rate_limit_ai_per_minute)
    await QuotaService(session).check_ai(user_id)
