"""Request / response shapes for tenants (platform admin only)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class TenantCreate(BaseModel):
    """Validate a new tenant's identity, calling limits, and contact settings."""

    slug: str = Field(
        min_length=2, max_length=50, pattern=r"^[a-z0-9-]+$", description="Short name, e.g. 'acme'"
    )
    name: str = Field(min_length=1)
    timezone: str = "UTC"
    calling_hours_start: int = Field(default=0, ge=0, le=23)
    calling_hours_end: int = Field(default=24, ge=1, le=24)
    daily_call_quota: int = Field(default=1000, ge=0)
    max_concurrent_calls: int = Field(default=10, ge=1)
    billing_email: str | None = None
    alert_email: str | None = None


class TenantOut(BaseModel):
    """Expose a tenant's saved settings and current operating status."""

    id: UUID
    slug: str
    name: str
    status: str
    timezone: str
    calling_hours_start: int
    calling_hours_end: int
    daily_call_quota: int
    max_concurrent_calls: int
    billing_email: str | None
    alert_email: str | None
    created_at: datetime


class ApiKeyCreate(BaseModel):
    """Validate the label attached to a newly issued tenant API key."""

    label: str = Field(default="api key", min_length=1, max_length=100)


class ApiKeyCreated(BaseModel):
    """Returned ONCE. We only keep the hash, so the key cannot be shown again later."""

    id: UUID
    tenant_id: UUID
    label: str
    api_key: str
    created_at: datetime
