"""Request / response shapes for call jobs (outbound calls waiting to be dialed)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class CallJobCreate(BaseModel):
    """Validate a request to schedule an outbound call for a customer."""

    customer_id: UUID
    agent_config_id: UUID | None = None
    reason: str = Field(min_length=1)
    scheduled_at: datetime | None = Field(default=None, description="Empty = call as soon as possible")
    idempotency_key: str | None = Field(
        default=None, max_length=200, description="Send the same key again and you get the same job back"
    )


class CallJobOut(BaseModel):
    """Expose a scheduled call's status, attempts, and links to related records."""

    id: UUID
    tenant_id: UUID
    customer_id: UUID
    agent_config_id: UUID | None
    campaign_id: UUID | None
    reason: str
    scheduled_at: datetime
    status: str
    attempts: int
    last_error: str | None
    call_id: UUID | None
    idempotency_key: str | None
    # No-answer redials (migration 013): the original job of the chain and which try this is.
    redial_of_job_id: UUID | None = None
    redial_number: int = 0
    created_at: datetime
    updated_at: datetime
