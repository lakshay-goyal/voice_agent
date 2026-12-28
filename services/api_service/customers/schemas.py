"""Request / response shapes for customers."""

from datetime import datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 'granted' = may be called, 'revoked' = said no, 'unknown' = never asked
ConsentStatus = Literal["granted", "revoked", "unknown"]


class CustomerCreate(BaseModel):
    """Validate contact details, calling consent, and timezone for a new customer."""

    full_name: str = Field(min_length=1)
    phone_number: str = Field(min_length=5, description="E.164 format, e.g. +15551234567")
    email: str | None = None
    notes: str | None = None
    do_not_call: bool = False
    consent_status: ConsentStatus = "granted"
    timezone: str | None = Field(
        default=None, description="IANA name, e.g. America/New_York. Empty = tenant timezone"
    )

    @field_validator("timezone")
    @classmethod
    def timezone_must_exist(cls, value: str | None) -> str | None:
        # The dispatcher uses this for calling hours, so a typo must fail here, not at dial time.
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"Unknown timezone: {value}")
        return value


class ConsentUpdate(BaseModel):
    """Only the fields you send are changed."""

    do_not_call: bool | None = None
    consent_status: ConsentStatus | None = None


class MemoryCreate(BaseModel):
    """A note a colleague wants the voice agent to remember about this customer."""

    model_config = ConfigDict(str_strip_whitespace=True)  # "   " is not a note

    # Short on purpose: memories are written into the assistant's prompt.
    content: str = Field(min_length=1, max_length=2000)


class MemoryOut(BaseModel):
    """Return one remembered fact and where it came from (a call or a note)."""

    id: UUID
    customer_id: UUID
    kind: Literal["call_summary", "note"]
    content: str
    occurred_at: datetime
    created_at: datetime


class CustomerOut(BaseModel):
    """Return a stored customer's contact details and calling restrictions."""

    id: UUID
    tenant_id: UUID
    full_name: str
    phone_number: str
    email: str | None
    notes: str | None
    do_not_call: bool
    consent_status: str
    timezone: str | None
    created_at: datetime
