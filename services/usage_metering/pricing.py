"""
Pricing - turns "what happened" into "how much it costs".

Kept apart from the consumer (single responsibility): the consumer decides
WHAT to record, this file decides the PRICE. Which price list applies to a
tenant at a given moment is decided in rate_card.py.

We use Decimal, not float, because floats cannot store money exactly
(0.1 + 0.2 != 0.3 with floats).
"""

from dataclasses import dataclass
from decimal import Decimal

from shared.config import Settings

USAGE_TYPE_VOICE_SECONDS = "voice_seconds"
USAGE_TYPE_TOOL_CALL = "tool_call"

UNIT_SECOND = "second"
UNIT_CALL = "call"

COST_PRECISION = Decimal("0.000001")   # round totals to 6 decimal places


def to_decimal(value: int | float | str | Decimal) -> Decimal:
    """
    Turn a number into a Decimal without float noise.

    str() first so 0.05 becomes exactly Decimal("0.05") and not
    Decimal("0.05000000000000000277...").
    """
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


@dataclass(frozen=True)
class UsageCharge:
    """One rated piece of usage: what, how much, at which price, from which price list."""

    usage_type: str
    quantity: Decimal
    unit: str
    unit_cost: Decimal
    total_cost: Decimal
    currency: str
    rate_card_id: str | None   # None = the fallback prices from settings were used


@dataclass(frozen=True)
class RateCard:
    """
    One price list.

    Normally loaded from the `rate_cards` table (per tenant). When a tenant
    has no rate card yet we fall back to RateCard.from_settings(settings).
    """

    price_per_voice_minute: Decimal
    price_per_tool_call: Decimal
    currency: str = "USD"
    rate_card_id: str | None = None

    @classmethod
    def from_settings(cls, settings: Settings) -> "RateCard":
        return cls(
            price_per_voice_minute=to_decimal(settings.price_per_voice_minute),
            price_per_tool_call=to_decimal(settings.price_per_tool_call),
            currency=settings.billing_currency,
            rate_card_id=None,
        )

    def price_voice_call(self, duration_seconds: int | float | str | Decimal) -> UsageCharge:
        """Voice is billed per second (the minute price divided by 60)."""
        quantity = to_decimal(duration_seconds)
        unit_cost = self.price_per_voice_minute / 60
        return self._make_charge(USAGE_TYPE_VOICE_SECONDS, quantity, UNIT_SECOND, unit_cost)

    def price_tool_call(self) -> UsageCharge:
        """Every successful tool call costs the same fixed price."""
        return self._make_charge(USAGE_TYPE_TOOL_CALL, Decimal(1), UNIT_CALL, self.price_per_tool_call)

    def _make_charge(self, usage_type: str, quantity: Decimal, unit: str, unit_cost: Decimal) -> UsageCharge:
        total_cost = (quantity * unit_cost).quantize(COST_PRECISION)
        return UsageCharge(
            usage_type=usage_type,
            quantity=quantity,
            unit=unit,
            unit_cost=unit_cost,
            total_cost=total_cost,
            currency=self.currency,
            rate_card_id=self.rate_card_id,
        )
