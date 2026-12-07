import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.config import get_settings


def _normalize_email(v: str) -> str:
    return v.strip().lower()


def _check_password(v: str) -> str:
    min_len = get_settings().password_min_length
    if len(v) < min_len:
        raise ValueError(f"Password must be at least {min_len} characters.")
    if len(v) > 256:
        raise ValueError("Password is too long.")
    if v.isdigit() or v.isalpha():
        raise ValueError("Password must mix letters with numbers or symbols.")
    return v


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    full_name: str = Field(default="", max_length=200)
    preferred_language: Literal["en", "ar"] = "en"

    _email = field_validator("email")(_normalize_email)
    _password = field_validator("password")(_check_password)

    @field_validator("full_name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        return v.strip()


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)

    _email = field_validator("email")(_normalize_email)


class EmailRequest(BaseModel):
    email: EmailStr

    _email = field_validator("email")(_normalize_email)


class TokenRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    new_password: str

    _password = field_validator("new_password")(_check_password)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str

    _password = field_validator("new_password")(_check_password)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: str
    email_verified: bool
    preferred_language: str
    theme: str
    created_at: datetime


class AuthResponse(TokenResponse):
    user: UserOut


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_agent: str | None
    ip_address: str | None
    created_at: datetime
    last_used_at: datetime
    current: bool = False


class MessageResponse(BaseModel):
    message: str
