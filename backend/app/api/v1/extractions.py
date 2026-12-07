"""Structured extraction API (spec §9.7) and its templates."""

import re
import uuid
from datetime import datetime
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import BaseModel, Field

from app.ai.extraction import registry, view
from app.api.deps import CurrentPrincipal, DbSession, limit_exports
from app.core.errors import ConflictError, NotFoundError
from app.reports.extraction_export import to_csv, to_json, to_xlsx
from app.repositories.users import UserRepository
from app.services.audit_service import AuditAction, AuditService
from app.services.extraction_service import ExtractionService, template_or_error

router = APIRouter(tags=["extraction"])
Lang = Literal["en", "ar"]


async def _lang(db, principal, lang: str | None) -> str:  # type: ignore[no-untyped-def]
    if lang:
        return lang
    user = await UserRepository(db).get_by_id(principal.user_id)
    return user.preferred_language if user and user.preferred_language in ("en", "ar") else "en"


# --------------------------------------------------------------------------- templates
@router.get("/extraction-templates")
async def list_templates(
    principal: CurrentPrincipal, db: DbSession, lang: Lang | None = None
) -> list[dict]:
    lg = await _lang(db, principal, lang)
    return [t.public(lg) for t in registry.templates().values()]


@router.get("/extraction-templates/suggest")
async def suggest_template(
    document_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> dict:
    ranked = await ExtractionService(db).suggest(principal, document_id)
    best = ranked[0] if ranked and ranked[0]["score"] > 0 else None
    return {"suggested": best["name"] if best else None, "scores": ranked}


@router.get("/extraction-templates/{name}")
async def get_template(
    name: str, principal: CurrentPrincipal, db: DbSession, lang: Lang | None = None
) -> dict:
    t = registry.get_template(name)
    if t is None:
        raise NotFoundError()
    return t.public(await _lang(db, principal, lang))


# --------------------------------------------------------------------------- extractions
class ExtractionCreate(BaseModel):
    document_id: uuid.UUID
    schema_name: str = Field(min_length=1, max_length=64)


class ExtractionOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    schema_name: str
    schema_version: int
    status: str
    progress: dict
    stats: dict
    error: str | None
    model_name: str | None
    prompt_version: str | None
    corrections: int
    created_at: datetime
    completed_at: datetime | None


def _out(e) -> ExtractionOut:  # type: ignore[no-untyped-def]
    c = e.corrections or {}
    n = (
        len(c.get("values") or {})
        + sum((c.get("added_rows") or {}).values())
        + sum(len(v) for v in (c.get("removed_rows") or {}).values())
    )
    return ExtractionOut(
        id=e.id,
        document_id=e.document_id,
        document_name=e.document_name,
        schema_name=e.schema_name,
        schema_version=e.schema_version,
        status=e.status,
        progress=e.progress or {},
        stats=e.stats or {},
        error=e.error,
        model_name=e.model_name,
        prompt_version=e.prompt_version,
        corrections=n,
        created_at=e.created_at,
        completed_at=e.completed_at,
    )


@router.post("/extractions", response_model=ExtractionOut, status_code=status.HTTP_202_ACCEPTED)
async def create(
    body: ExtractionCreate, principal: CurrentPrincipal, db: DbSession
) -> ExtractionOut:
    service = ExtractionService(db)
    ext = await service.create(
        principal, body.document_id, body.schema_name, await _lang(db, principal, None)
    )
    await db.commit()
    service.dispatch_pending()
    return _out(ext)


@router.get("/extractions", response_model=list[ExtractionOut])
async def list_extractions(
    principal: CurrentPrincipal,
    db: DbSession,
    document_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[ExtractionOut]:
    rows = await ExtractionService(db).list_for(principal, limit, offset, document_id)
    return [_out(e) for e in rows]


@router.get("/extractions/{extraction_id}", response_model=ExtractionOut)
async def get(
    extraction_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession
) -> ExtractionOut:
    return _out(await ExtractionService(db).get(principal, extraction_id))


async def _view(db, principal, extraction_id: uuid.UUID, lang: str | None):  # type: ignore[no-untyped-def]
    ext = await ExtractionService(db).get(principal, extraction_id)
    if ext.status != "complete":
        raise ConflictError("The extraction hasn't finished yet.", code="not_complete")
    t = template_or_error(ext.schema_name)
    lg = await _lang(db, principal, lang)
    return ext, t, view.build(t, ext.result or {}, ext.corrections or {}, lg), lg


@router.get("/extractions/{extraction_id}/result")
async def result(
    extraction_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession, lang: Lang | None = None
) -> dict:
    """`data` is the clean JSON (corrections applied); `fields`/`rows` add per-value status,
    confidence, source page and highlight boxes; `checks` are arithmetic/date checks."""
    ext, t, v, lg = await _view(db, principal, extraction_id, lang)
    return {"extraction": _out(ext).model_dump(mode="json"), "template": t.public(lg), **v}


class FieldEdit(BaseModel):
    path: str = Field(min_length=1, max_length=200)
    value: Any = None


async def _audit(db, principal, ext, what: str, path: str | None = None) -> None:  # type: ignore[no-untyped-def]
    await AuditService(db).record(
        AuditAction.EXTRACTION_CORRECTED,
        actor_id=principal.user_id,
        resource_type="extraction",
        resource_id=ext.id,
        metadata={"change": what, "path": path},
    )


@router.patch("/extractions/{extraction_id}/fields", response_model=ExtractionOut)
async def correct_field(
    extraction_id: uuid.UUID, body: FieldEdit, principal: CurrentPrincipal, db: DbSession
) -> ExtractionOut:
    ext = await ExtractionService(db).set_value(principal, extraction_id, body.path, body.value)
    await _audit(db, principal, ext, "set", body.path)
    await db.commit()
    return _out(ext)


@router.delete("/extractions/{extraction_id}/fields/{path}", response_model=ExtractionOut)
async def revert_field(
    extraction_id: uuid.UUID, path: str, principal: CurrentPrincipal, db: DbSession
) -> ExtractionOut:
    ext = await ExtractionService(db).revert(principal, extraction_id, path)
    await _audit(db, principal, ext, "revert", path)
    await db.commit()
    return _out(ext)


class RowAdd(BaseModel):
    field: str = Field(min_length=1, max_length=64)


@router.post("/extractions/{extraction_id}/rows", response_model=ExtractionOut)
async def add_row(
    extraction_id: uuid.UUID, body: RowAdd, principal: CurrentPrincipal, db: DbSession
) -> ExtractionOut:
    ext = await ExtractionService(db).add_row(principal, extraction_id, body.field)
    await _audit(db, principal, ext, "add_row", body.field)
    await db.commit()
    return _out(ext)


@router.delete("/extractions/{extraction_id}/rows/{field}/{index}", response_model=ExtractionOut)
async def remove_row(
    extraction_id: uuid.UUID, field: str, index: int, principal: CurrentPrincipal, db: DbSession
) -> ExtractionOut:
    ext = await ExtractionService(db).remove_row(principal, extraction_id, field, index)
    await _audit(db, principal, ext, "remove_row", f"{field}.{index}")
    await db.commit()
    return _out(ext)


MEDIA = {
    "json": "application/json",
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


@router.get("/extractions/{extraction_id}/export", dependencies=[Depends(limit_exports)])
async def export(
    extraction_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    format: Literal["json", "csv", "xlsx"] = "json",
    lang: Lang | None = None,
) -> Response:
    ext, t, v, lg = await _view(db, principal, extraction_id, lang)
    content = (
        to_json(ext, t, v)
        if format == "json"
        else to_csv(ext, t, v, lg)
        if format == "csv"
        else to_xlsx(ext, t, v, lg)
    )
    await AuditService(db).record(
        AuditAction.REPORT_EXPORTED,
        actor_id=principal.user_id,
        resource_type="extraction",
        resource_id=ext.id,
        metadata={"format": format},
    )
    await db.commit()
    stem = re.sub(r"[^\w\-]+", "_", f"{t.name}_{ext.document_name}", flags=re.UNICODE)[:120]
    ascii_name = stem.encode("ascii", "replace").decode().replace("?", "_")
    return Response(
        content,
        media_type=MEDIA[format],
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}.{format}"; '
            f"filename*=UTF-8''{quote(stem)}.{format}",
            "Cache-Control": "private, no-store",
        },
    )


@router.delete("/extractions/{extraction_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete(extraction_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> Response:
    await ExtractionService(db).delete(principal, extraction_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
