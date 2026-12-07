import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class UpdateProfileRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    preferred_language: Literal["en", "ar"] | None = None
    theme: Literal["light", "dark", "system"] | None = None


class DeleteAccountRequest(BaseModel):
    password: str = Field(max_length=256)


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    action: str
    created_at: datetime


class QuickAction(BaseModel):
    key: str
    available: bool


class DashboardOut(BaseModel):
    """Counts are real queries; features not yet built report `available: false`."""

    total_documents: int
    documents_processing: int
    recent_documents: list[dict]
    recent_conversations: list[dict]
    recent_comparisons: list[dict]
    recent_activity: list[ActivityOut]
    quick_actions: list[QuickAction]


class AdminUserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: str
    is_active: bool
    email_verified: bool
    last_login_at: datetime | None
    created_at: datetime


class AdminUpdateUserRequest(BaseModel):
    is_active: bool | None = None
    role: Literal["user", "admin"] | None = None


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_id: uuid.UUID | None
    action: str
    resource_type: str | None
    resource_id: uuid.UUID | None
    ip_address: str | None
    created_at: datetime
