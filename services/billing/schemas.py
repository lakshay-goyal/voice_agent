"""
Pydantic models at billing's boundaries:
    - the usage.recorded payload we consume (validated before we bill it)
    - the request / response bodies of the internal job endpoints
"""

from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from services.billing.invoice_totals import parse_money


class RatedUsagePayload(BaseModel):
    """Payload of `usage.recorded` (see docs/CONTRACTS.md). Money may arrive as string or number."""

    usage_record_id: int | None = None
    source_key: str = Field(min_length=1)
    usage_type: str = Field(min_length=1)
    quantity: Decimal
    unit: str | None = None
    unit_cost: Decimal
    total_cost: Decimal
    currency: str = Field(min_length=3, max_length=3)
    rate_card_id: str | None = None

    @field_validator("quantity", "unit_cost", "total_cost", mode="before")
    @classmethod
    def parse_decimal(cls, value):
        return parse_money(value)

    @field_validator("total_cost")
    @classmethod
    def total_cost_not_negative(cls, value: Decimal) -> Decimal:
        if value < 0:
            raise ValueError("total_cost must not be negative")
        return value


class CloseBillingPeriodRequest(BaseModel):
    """Control whether billing may close the current, unfinished period."""

    force_current_period: bool = False


class CloseBillingPeriodSummary(BaseModel):
    """Report invoice and payment totals from a billing period close operation."""

    invoices_finalized: int = 0
    invoices_skipped: int = 0
    payments_succeeded: int = 0
    payments_failed: int = 0
    payments_pending: int = 0
    zero_amount_invoices: int = 0


class ReconcilePaymentsSummary(BaseModel):
    """Report how pending payments changed after checking the payment provider."""

    payments_checked: int = 0
    payments_succeeded: int = 0
    payments_failed: int = 0
    payments_still_pending: int = 0
