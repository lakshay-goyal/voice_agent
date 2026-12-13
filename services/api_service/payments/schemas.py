"""Pydantic shape of a payment provider webhook (see docs/CONTRACTS.md "Payment webhooks")."""

from typing import Literal

from pydantic import BaseModel, Field


class PaymentWebhookData(BaseModel):
    """Validate the provider's payment reference and optional failure detail."""

    provider_payment_id: str = Field(min_length=1)
    error: str | None = None


class PaymentWebhook(BaseModel):
    """Validate the payment event envelope before applying a provider update."""

    event_id: str = Field(min_length=1)
    type: Literal["payment.succeeded", "payment.failed"]
    account_id: str = Field(min_length=1)
    data: PaymentWebhookData
