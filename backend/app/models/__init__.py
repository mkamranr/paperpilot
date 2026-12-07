"""All ORM models are imported here so Alembic autogenerate and metadata see them."""

from app.models.audit import AuditLog
from app.models.auth import OneTimeToken, RefreshToken, UserSession
from app.models.chat import (
    Conversation,
    ConversationDocument,
    DocumentSummary,
    Message,
    MessageFeedback,
)
from app.models.comparison import Comparison, ComparisonDifference
from app.models.extraction import Extraction
from app.models.document import Document, DocumentChunk, DocumentPage, ProcessingJob, UsageEvent
from app.models.organization import Organization, OrganizationMember
from app.models.settings import SystemSetting, UserQuota
from app.models.user import User

__all__ = [
    "AuditLog",
    "Comparison",
    "ComparisonDifference",
    "Conversation",
    "ConversationDocument",
    "DocumentSummary",
    "Extraction",
    "Message",
    "MessageFeedback",
    "Document",
    "DocumentChunk",
    "DocumentPage",
    "ProcessingJob",
    "UsageEvent",
    "OneTimeToken",
    "Organization",
    "OrganizationMember",
    "RefreshToken",
    "SystemSetting",
    "UserQuota",
    "User",
    "UserSession",
]
