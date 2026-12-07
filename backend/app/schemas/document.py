import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.document_processing.validation import sanitize_filename


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    mime_type: str
    file_type: str
    file_size: int
    checksum: str
    page_count: int | None
    language: str | None
    document_type: str | None
    status: str
    ocr_status: str
    extraction_status: str | None
    processing_error: str | None
    created_at: datetime
    updated_at: datetime
    processed_at: datetime | None
    parser: str | None = None
    ocr_engine: str | None = None
    ocr_confidence: float | None = None
    chunk_count: int | None = None
    embedding_model: str | None = None
    indexed_at: datetime | None = None
    sensitive: dict = {}  # {type: {count, pages}} — counts only, never the values

    @model_validator(mode="before")
    @classmethod
    def _sensitive(cls, data):  # type: ignore[no-untyped-def]
        meta = getattr(data, "metadata_", None)
        if isinstance(meta, dict) and not isinstance(data, dict):
            return {
                **{k: getattr(data, k, None) for k in cls.model_fields if k != "sensitive"},
                "sensitive": meta.get("sensitive") or {},
            }
        return data


class DocumentList(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int


class UploadError(BaseModel):
    filename: str
    code: str
    message: str
    existing_document_id: uuid.UUID | None = None


class UploadResult(BaseModel):
    documents: list[DocumentOut]
    errors: list[UploadError]


class DocumentStatusOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    ocr_status: str
    page_count: int | None
    processing_error: str | None
    updated_at: datetime


class PageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page_number: int
    extracted_text: str
    char_count: int
    needs_ocr: bool
    ocr_used: bool
    ocr_confidence: float | None
    ocr_engine: str | None = None
    language: str | None
    width: float | None = None
    height: float | None = None
    blocks: list[dict] = []
    low_confidence: bool = False


class DocumentUpdate(BaseModel):
    filename: str | None = Field(default=None, min_length=1, max_length=255)
    document_type: str | None = Field(default=None, max_length=64)

    @field_validator("filename")
    @classmethod
    def _clean(cls, v: str | None) -> str | None:
        return sanitize_filename(v) if v is not None else None


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    job_type: str
    owner_id: uuid.UUID | None
    document_id: uuid.UUID | None
    status: str
    attempts: int
    max_attempts: int
    last_error: str | None
    locked_by: str | None
    heartbeat_at: datetime | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None
