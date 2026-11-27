"""Pydantic models for the login and user endpoints (the HTTP boundary)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

# Deliberately simple: "something@something". Real verification = sending an email.
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+$"


class LoginRequest(BaseModel):
    tenant_slug: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=1, max_length=200)


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class MeOut(BaseModel):
    tenant_id: UUID
    role: str
    user_id: UUID | None = None
    email: str | None = None
    is_platform_admin: bool = False


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=EMAIL_PATTERN)
    password: str = Field(min_length=10, max_length=200)
    role: Literal["owner", "admin", "viewer"] = "viewer"


class UserOut(BaseModel):
    """No password_hash here on purpose: it never leaves the database layer."""

    id: UUID
    tenant_id: UUID
    email: str
    role: str
    active: bool
    created_at: datetime
    last_login_at: datetime | None = None
