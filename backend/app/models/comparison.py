import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Comparison(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A comparison of two documents (spec §8.1). Also used for translation verification
    (comparison_type="translation", Milestone 6)."""

    __tablename__ = "comparisons"
    __table_args__ = (Index("ix_comparisons_owner_created", "owner_id", "created_at"),)

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    document_a_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), index=True
    )
    document_b_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL"), index=True
    )
    # Names kept so a report stays readable if a document is later deleted.
    document_a_name: Mapped[str] = mapped_column(String(255), nullable=False)
    document_b_name: Mapped[str] = mapped_column(String(255), nullable=False)
    comparison_type: Mapped[str] = mapped_column(String(32), nullable=False)
    options: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    progress: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    summary: Mapped[str | None] = mapped_column(Text)
    stats: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # Aligned rows for the side-by-side view: [{a: idx|null, b: idx|null, d: diff_no|null}]
    # plus the segment texts/pages of both documents.
    alignment: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    severity_policy: Mapped[str | None] = mapped_column(String(32))
    model_name: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ComparisonDifference(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "comparison_differences"
    __table_args__ = (Index("ix_comparison_differences_cmp_no", "comparison_id", "number"),)

    comparison_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("comparisons.id", ondelete="CASCADE"), nullable=False
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)  # display id, 1-based
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    original_text: Mapped[str | None] = mapped_column(Text)
    revised_text: Mapped[str | None] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    original_page: Mapped[int | None] = mapped_column(Integer)
    revised_page: Mapped[int | None] = mapped_column(Integer)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    review_recommended: Mapped[bool] = mapped_column(nullable=False, default=False)
    # flags, rule reasons, word-level diff ops, bboxes, llm result, section, segment indexes
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)
