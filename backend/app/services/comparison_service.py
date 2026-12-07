import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.comparison.severity import rank
from app.core.config import get_settings
from app.core.errors import AppError, ConflictError
from app.core.principal import Principal
from app.core.security import utcnow
from app.models.comparison import Comparison, ComparisonDifference
from app.models.document import DocumentPage, DocumentStatus, JobType, ProcessingJob
from app.repositories.base import OwnedRepository
from app.repositories.documents import DocumentRepository, JobRepository, UsageRepository
from app.services.quota_service import guard_ai

COMPARISON_TYPES = ("version", "contract", "text", "semantic", "financial")


class ComparisonRepository(OwnedRepository[Comparison]):
    model = Comparison


class ComparisonService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ComparisonRepository(session)
        self.docs = DocumentRepository(session)
        self.to_dispatch: list[tuple[str, uuid.UUID]] = []

    async def create(
        self,
        principal: Principal,
        a_id: uuid.UUID,
        b_id: uuid.UUID,
        comparison_type: str,
        options: dict,
    ) -> Comparison:
        if a_id == b_id:
            raise AppError("Choose two different documents.", code="same_document")
        if comparison_type == "translation":
            raise AppError(
                "Translation verification has its own workspace.",
                code="use_translation_verification",
            )
        a = await self.docs.get_for(principal, a_id)
        b = await self.docs.get_for(principal, b_id)
        not_ready = [d.filename for d in (a, b) if d.status != DocumentStatus.READY]
        if not_ready:
            raise ConflictError("Not ready yet: " + ", ".join(not_ready), code="not_ready")
        await guard_ai(self.session, principal.user_id)
        cmp = Comparison(
            owner_id=principal.user_id,
            organization_id=principal.organization_id,
            document_a_id=a.id,
            document_b_id=b.id,
            document_a_name=a.filename,
            document_b_name=b.filename,
            comparison_type=comparison_type,
            options=options,
            status="queued",
            progress={"stage": "queued"},
            severity_policy=get_settings().comparison_severity_policy,
        )
        self.session.add(cmp)
        await self.session.flush()
        job = ProcessingJob(
            job_type=JobType.COMPARE_DOCUMENTS,
            owner_id=principal.user_id,
            document_id=a.id,
            idempotency_key=f"compare:{cmp.id}:1",
            payload={"comparison_id": str(cmp.id)},
            max_attempts=get_settings().job_max_attempts,
            dispatched_at=utcnow(),
        )
        await JobRepository(self.session).add(job)
        await UsageRepository(self.session).record(
            principal.user_id, "comparisons", 1, resource_id=cmp.id
        )
        self.to_dispatch.append((job.job_type, job.id))
        return cmp

    async def get(self, principal: Principal, cid: uuid.UUID) -> Comparison:
        return await self.repo.get_for(principal, cid)

    async def list_for(
        self, principal: Principal, limit: int, offset: int, *, translations: bool = False
    ) -> list[Comparison]:
        type_filter = (
            Comparison.comparison_type == "translation"
            if translations
            else Comparison.comparison_type != "translation"
        )
        stmt = (
            self.repo.scoped(principal, type_filter)
            .order_by(Comparison.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list((await self.session.execute(stmt)).scalars())

    async def create_translation(
        self,
        principal: Principal,
        source_id: uuid.UUID,
        translation_id: uuid.UUID,
        ui_language: str,
    ) -> Comparison:
        if source_id == translation_id:
            raise AppError("Choose two different documents.", code="same_document")
        src = await self.docs.get_for(principal, source_id)
        tgt = await self.docs.get_for(principal, translation_id)
        not_ready = [d.filename for d in (src, tgt) if d.status != DocumentStatus.READY]
        if not_ready:
            raise ConflictError("Not ready yet: " + ", ".join(not_ready), code="not_ready")
        langs = {src.language, tgt.language}
        if not ({"ar", "en"} <= langs or "mixed" in langs or None in langs):
            raise AppError(
                "Translation verification needs one Arabic and one English document "
                f"(detected: {src.language or 'unknown'} and {tgt.language or 'unknown'}).",
                code="language_pair",
            )
        await guard_ai(self.session, principal.user_id)
        cmp = Comparison(
            owner_id=principal.user_id,
            organization_id=principal.organization_id,
            document_a_id=src.id,
            document_b_id=tgt.id,
            document_a_name=src.filename,
            document_b_name=tgt.filename,
            comparison_type="translation",
            options={"ui_language": ui_language},
            status="queued",
            progress={"stage": "queued"},
        )
        self.session.add(cmp)
        await self.session.flush()
        job = ProcessingJob(
            job_type=JobType.VERIFY_TRANSLATION,
            owner_id=principal.user_id,
            document_id=src.id,
            idempotency_key=f"translation:{cmp.id}:1",
            payload={"comparison_id": str(cmp.id)},
            max_attempts=get_settings().job_max_attempts,
            dispatched_at=utcnow(),
        )
        await JobRepository(self.session).add(job)
        await UsageRepository(self.session).record(
            principal.user_id, "translation_verifications", 1, resource_id=cmp.id
        )
        self.to_dispatch.append((job.job_type, job.id))
        return cmp

    async def differences(
        self,
        principal: Principal,
        cid: uuid.UUID,
        *,
        severity: list[str] | None = None,
        category: list[str] | None = None,
        min_severity: str | None = None,
        include_unchanged: bool = False,
    ) -> list[ComparisonDifference]:
        cmp = await self.get(principal, cid)
        stmt = select(ComparisonDifference).where(ComparisonDifference.comparison_id == cmp.id)
        if not include_unchanged:
            stmt = stmt.where(ComparisonDifference.category != "UNCHANGED")
        if severity:
            stmt = stmt.where(ComparisonDifference.severity.in_(severity))
        if category:
            stmt = stmt.where(ComparisonDifference.category.in_(category))
        rows = list(
            (await self.session.execute(stmt.order_by(ComparisonDifference.number))).scalars()
        )
        if min_severity:
            rows = [r for r in rows if rank(r.severity) >= rank(min_severity)]
        return rows

    async def delete(self, principal: Principal, cid: uuid.UUID) -> None:
        cmp = await self.get(principal, cid)
        await self.session.execute(delete(Comparison).where(Comparison.id == cmp.id))

    def dispatch_pending(self) -> None:
        from app.workers.dispatch import get_dispatcher

        for job_type, job_id in self.to_dispatch:
            get_dispatcher().dispatch(job_type, job_id)
        self.to_dispatch.clear()


async def load_pages(session: AsyncSession, document_id: uuid.UUID) -> list[dict]:
    """Pages with their stored blocks; falls back to plain page text for documents processed
    before blocks were stored."""
    rows = await session.execute(
        select(DocumentPage)
        .where(DocumentPage.document_id == document_id)
        .order_by(DocumentPage.page_number)
    )
    pages = []
    for p in rows.scalars():
        blocks = (p.metadata_ or {}).get("blocks")
        if not blocks and p.extracted_text:
            blocks = [{"type": "paragraph", "text": p.extracted_text, "bbox": None}]
        pages.append({"page_number": p.page_number, "blocks": blocks or []})
    return pages


async def delete_for_document(session: AsyncSession, document_id: uuid.UUID) -> None:
    """Comparisons embed document text, so they go when either document is deleted."""
    await session.execute(
        delete(Comparison).where(
            (Comparison.document_a_id == document_id) | (Comparison.document_b_id == document_id)
        )
    )
