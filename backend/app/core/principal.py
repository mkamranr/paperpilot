"""The authenticated caller. Every service and repository call that touches user data takes one.

Authorization is decided here and in repositories, never by the frontend and never by an LLM.
"""

import uuid
from dataclasses import dataclass

from app.models.user import UserRole


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    session_id: uuid.UUID
    role: str
    organization_id: uuid.UUID | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == UserRole.ADMIN
