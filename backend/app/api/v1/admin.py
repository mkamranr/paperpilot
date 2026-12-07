import uuid

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.api.deps import AdminPrincipal, DbSession
from app.core.errors import AppError, NotFoundError
from app.repositories.audit import AuditRepository
from app.repositories.documents import JobRepository, UsageRepository
from app.repositories.users import UserRepository
from app.schemas.document import JobOut
from app.schemas.user import AdminUpdateUserRequest, AdminUserOut, AuditLogOut
from app.services.audit_service import AuditAction, AuditService
from app.services.user_service import UserService
from app.workers import pipeline
from app.workers.dispatch import get_dispatcher

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/users", response_model=list[AdminUserOut])
async def list_users(
    _: AdminPrincipal,
    db: DbSession,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[AdminUserOut]:
    users = await UserRepository(db).list_all(limit=limit, offset=offset, query=q)
    return [AdminUserOut.model_validate(u) for u in users]


@router.patch("/users/{user_id}", response_model=AdminUserOut)
async def update_user(
    user_id: uuid.UUID, body: AdminUpdateUserRequest, admin: AdminPrincipal, db: DbSession
) -> AdminUserOut:
    user = await UserService(db).admin_update_user(admin, user_id, body)
    return AdminUserOut.model_validate(user)


@router.get("/audit-logs", response_model=list[AuditLogOut])
async def audit_logs(
    _: AdminPrincipal,
    db: DbSession,
    actor_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[AuditLogOut]:
    logs = await AuditRepository(db).list_all(limit=limit, offset=offset, actor_id=actor_id)
    return [AuditLogOut.model_validate(entry) for entry in logs]


@router.get("/usage")
async def usage(_: AdminPrincipal, db: DbSession) -> dict:
    return {
        "users": await UserRepository(db).count_active(),
        "totals": await UsageRepository(db).totals(),
    }


@router.get("/jobs", response_model=list[JobOut])
async def list_jobs(
    _: AdminPrincipal,
    db: DbSession,
    status: str | None = Query(default=None, max_length=16),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[JobOut]:
    jobs = await JobRepository(db).list_recent(status=status, limit=limit, offset=offset)
    return [JobOut.model_validate(j) for j in jobs]


@router.get("/jobs/summary")
async def jobs_summary(_: AdminPrincipal, db: DbSession) -> dict[str, int]:
    return await JobRepository(db).count_by_status()


@router.post("/jobs/{job_id}/retry", response_model=JobOut)
async def retry_job(job_id: uuid.UUID, admin: AdminPrincipal, db: DbSession) -> JobOut:
    job = await pipeline.admin_retry_job(job_id)
    if job is None:
        raise NotFoundError()
    await AuditService(db).record(
        AuditAction.ADMIN_JOB_RETRIED,
        actor_id=admin.user_id,
        resource_type="job",
        resource_id=job_id,
    )
    get_dispatcher().dispatch(job.job_type, job.id)
    return JobOut.model_validate(job)


@router.post("/reindex")
async def reindex_all(admin: AdminPrincipal, db: DbSession) -> dict[str, int]:
    """Re-embed every ready document, e.g. after changing EMBEDDING_MODEL."""
    from app.models.document import Document, DocumentStatus, JobType
    from app.repositories.documents import DocumentRepository
    from app.workers.pipeline import _create_index_job

    ids = await DocumentRepository(db).ready_document_ids()
    jobs = []
    for doc_id in ids:
        doc = await db.get(Document, doc_id)
        if doc is None:
            continue
        doc.status = DocumentStatus.INDEXING
        jobs.append(await _create_index_job(db, doc))
    await AuditService(db).record(
        AuditAction.ADMIN_REINDEX, actor_id=admin.user_id, metadata={"documents": len(jobs)}
    )
    await db.commit()
    for job in jobs:
        get_dispatcher().dispatch(JobType.INDEX_DOCUMENT, job.id)
    return {"queued": len(jobs)}


# --------------------------------------------------------------------------- M8: operations
@router.get("/models")
async def models(admin: AdminPrincipal) -> dict:
    """Model availability (spec §9.9). AI providers are configured in the environment (.env);
    this view is read-only so a compromised admin session can't redirect documents to an
    external service."""
    from app.api.v1.health import health_ai
    from app.core.config import get_settings

    info = await health_ai(admin)
    s = get_settings()
    info["llm"]["base_url_host"] = s.llm_base_url.split("//")[-1].split("/")[0]
    info["configured_in"] = "environment (.env) — restart the services after changing it"
    return info


@router.get("/organizations")
async def organizations(_: AdminPrincipal, db: DbSession) -> list[dict]:
    from sqlalchemy import func, select

    from app.models.organization import Organization, OrganizationMember

    rows = await db.execute(
        select(Organization, func.count(OrganizationMember.id))
        .outerjoin(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .group_by(Organization.id)
        .order_by(Organization.created_at.desc())
    )
    return [
        {
            "id": str(o.id),
            "name": o.name,
            "plan": o.plan,
            "members": int(n),
            "created_at": o.created_at.isoformat(),
        }
        for o, n in rows.all()
    ]


@router.get("/overview")
async def overview(_: AdminPrincipal, db: DbSession) -> dict:
    """Application health at a glance: users, documents, storage, jobs, queues, scanner."""
    from sqlalchemy import func, select

    from app.core.metrics import queue_depths
    from app.models.document import Document
    from app.security.scanner import get_scanner

    docs = (
        await db.execute(
            select(Document.status, func.count(), func.coalesce(func.sum(Document.file_size), 0))
            .where(Document.deleted_at.is_(None))
            .group_by(Document.status)
        )
    ).all()
    scanner = get_scanner()
    return {
        "users": await UserRepository(db).count_active(),
        "documents": {str(st): int(n) for st, n, _ in docs},
        "storage_bytes": int(sum(int(b) for *_, b in docs)),
        "jobs": await JobRepository(db).count_by_status(),
        "queues": await queue_depths(),
        "malware_scanner": {"name": scanner.name, "healthy": await scanner.health()},
    }


class SettingsBody(BaseModel):
    quota_defaults: dict | None = None
    retention: dict | None = None


async def _settings_out(db) -> dict:  # type: ignore[no-untyped-def]
    from app.services.quota_service import QuotaService, env_defaults
    from app.services.retention_service import get_retention

    return {
        "quota_defaults": await QuotaService(db).defaults(),
        "quota_env_defaults": env_defaults(),
        "retention": await get_retention(db),
    }


@router.get("/settings")
async def get_settings_(_: AdminPrincipal, db: DbSession) -> dict:
    return await _settings_out(db)


@router.put("/settings")
async def put_settings(body: SettingsBody, admin: AdminPrincipal, db: DbSession) -> dict:
    """Workspace quota defaults and retention. 0/null = unlimited / keep forever."""
    from app.models.settings import SystemSetting
    from app.services.quota_service import clean_limits
    from app.services.retention_service import clean_retention

    try:
        updates = {}
        if body.quota_defaults is not None:
            updates["quota_defaults"] = clean_limits(body.quota_defaults)
        if body.retention is not None:
            updates["retention"] = clean_retention(body.retention)
    except ValueError as exc:
        raise AppError(str(exc), code="invalid_setting") from exc
    for key, value in updates.items():
        row = await db.get(SystemSetting, key)
        if row is None:
            db.add(SystemSetting(key=key, value=value, updated_by=admin.user_id))
        else:
            row.value, row.updated_by = {**row.value, **value}, admin.user_id
    await AuditService(db).record(
        AuditAction.SETTINGS_UPDATED,
        actor_id=admin.user_id,
        resource_type="settings",
        metadata={k: v for k, v in updates.items()},
    )
    await db.commit()
    return await _settings_out(db)


@router.get("/users/{user_id}/quota")
async def get_user_quota(user_id: uuid.UUID, _: AdminPrincipal, db: DbSession) -> dict:
    from app.services.quota_service import QuotaService

    if await UserRepository(db).get_by_id(user_id) is None:
        raise NotFoundError()
    q = QuotaService(db)
    return {"override": await q.override(user_id), "status": await q.status(user_id)}


@router.put("/users/{user_id}/quota")
async def put_user_quota(
    user_id: uuid.UUID, body: dict, admin: AdminPrincipal, db: DbSession
) -> dict:
    """Body: {limit_name: n | 0 | null}. Only the given limits are overridden; send
    DELETE to go back to the workspace defaults."""
    from app.models.settings import UserQuota
    from app.services.quota_service import clean_limits

    if await UserRepository(db).get_by_id(user_id) is None:
        raise NotFoundError()
    try:
        limits = clean_limits(body)
    except ValueError as exc:
        raise AppError(str(exc), code="invalid_setting") from exc
    row = await db.get(UserQuota, user_id)
    if row is None:
        db.add(UserQuota(user_id=user_id, limits=limits, updated_by=admin.user_id))
    else:
        row.limits, row.updated_by = {**row.limits, **limits}, admin.user_id
    await AuditService(db).record(
        AuditAction.QUOTA_UPDATED,
        actor_id=admin.user_id,
        resource_type="user",
        resource_id=user_id,
        metadata={"limits": limits},
    )
    await db.commit()
    return await get_user_quota(user_id, admin, db)


@router.delete("/users/{user_id}/quota")
async def delete_user_quota(user_id: uuid.UUID, admin: AdminPrincipal, db: DbSession) -> dict:
    from app.models.settings import UserQuota

    row = await db.get(UserQuota, user_id)
    if row is not None:
        await db.delete(row)
        await AuditService(db).record(
            AuditAction.QUOTA_UPDATED,
            actor_id=admin.user_id,
            resource_type="user",
            resource_id=user_id,
            metadata={"limits": "defaults"},
        )
        await db.commit()
    return await get_user_quota(user_id, admin, db)
