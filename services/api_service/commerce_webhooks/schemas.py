"""
Pydantic models for the commerce webhook body (docs/CONTRACTS.md, "Commerce webhooks").

Validation happens at the boundary, so the rest of the code can trust the shape.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class CommerceWebhookData(BaseModel):
    """The "data" part. Order id + phone are needed for known types; stores may add more fields."""

    # Keep unknown fields (reason, new_eta, tracking_number, ...) - they become the event "details".
    model_config = ConfigDict(extra="allow")

    order_id: str | None = Field(default=None, max_length=100)
    customer_phone: str | None = Field(default=None, max_length=32)
    customer_name: str | None = Field(default=None, max_length=200)


class CommerceWebhook(BaseModel):
    """The whole webhook body sent by the store."""

    event_id: str = Field(min_length=1, max_length=200)
    type: str = Field(min_length=1, max_length=100)
    store_id: str = Field(min_length=1, max_length=200)
    occurred_at: datetime | None = None
    data: CommerceWebhookData = Field(default_factory=CommerceWebhookData)
