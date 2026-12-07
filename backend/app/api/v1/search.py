import uuid
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.ai.rag.vector_index import SearchFilters
from app.api.deps import CurrentPrincipal, DbSession
from app.core import rate_limit
from app.services.search_service import SearchService

router = APIRouter(tags=["search"])


class SearchFiltersIn(BaseModel):
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=200)
    language: list[str] | None = Field(default=None, max_length=10)
    document_type: list[str] | None = Field(default=None, max_length=20)
    file_type: list[Literal["pdf", "docx", "txt", "png", "jpeg"]] | None = None


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    filters: SearchFiltersIn = Field(default_factory=SearchFiltersIn)
    mode: Literal["hybrid", "semantic", "keyword"] = "hybrid"
    limit: int = Field(default=20, ge=1, le=50)


class SearchHit(BaseModel):
    document_id: uuid.UUID
    filename: str
    chunk_id: uuid.UUID
    page_start: int
    page_end: int
    section: str
    snippet: str
    score: float
    language: str | None
    from_ocr: bool
    low_ocr_confidence: bool
    bboxes: list[dict]


class SearchResponse(BaseModel):
    query: str
    mode: str
    results: list[SearchHit]


@router.post("/search", response_model=SearchResponse)
async def search(
    body: SearchRequest, request: Request, principal: CurrentPrincipal, db: DbSession
) -> SearchResponse:
    await rate_limit.enforce(f"search:{principal.user_id}", 60)
    f = body.filters
    results = await SearchService(db).search(
        principal,
        body.query.strip(),
        SearchFilters(
            document_ids=f.document_ids,
            languages=f.language,
            document_types=f.document_type,
            file_types=list(f.file_type) if f.file_type else None,
        ),
        limit=body.limit,
        mode=body.mode,
    )
    return SearchResponse(
        query=body.query,
        mode=body.mode,
        results=[SearchHit.model_validate(r, from_attributes=True) for r in results],
    )
