"""Request / response shapes for transfer destinations and call transfers."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class TransferDestinationCreate(BaseModel):
    """A human support number the tenant approves for live transfers."""

    name: str = Field(min_length=1, max_length=200)
    # E.164: a plus sign and 8-15 digits. Strict, because calls are forwarded to it.
    phone_number: str = Field(pattern=r"^\+[1-9][0-9]{7,14}$", description="E.164, e.g. +15559990001")
    is_default: bool = False


class TransferDestinationOut(BaseModel):
    """Return an available human support destination and its routing settings."""

    id: UUID
    tenant_id: UUID
    name: str
    phone_number: str
    is_default: bool
    active: bool
    created_at: datetime


class CallTransferOut(BaseModel):
    """Expose the destination, status, and timing of a requested call handoff."""

    id: UUID
    tenant_id: UUID
    call_id: UUID
    destination_id: UUID | None
    destination_number: str
    reason: str | None
    status: str
    requested_at: datetime
    completed_at: datetime | None
    provider_tool_call_id: str | None
