"""
Rate card selection - which price list applies to a tenant at a moment.

Each tenant has rows in `rate_cards` with an `effective_from` date. A price
change is a NEW row, so usage is always priced with the card that was valid
WHEN the usage happened (not the card that is valid when we process it).

This file is pure logic (no database) so it is easy to unit test.
The SQL lives in repository.py.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from services.usage_metering.pricing import RateCard, to_decimal


@dataclass(frozen=True)
class StoredRateCard:
    """One row of the `rate_cards` table, as plain Python values."""

    rate_card_id: str
    currency: str
    price_per_voice_minute: Decimal
    price_per_tool_call: Decimal
    effective_from: datetime


def select_effective_rate_card(
    stored_rate_cards: list[StoredRateCard],
    usage_time: datetime,
    fallback: RateCard,
) -> RateCard:
    """
    Pick the newest rate card whose effective_from is not after usage_time.

    If the tenant has no card that is valid yet, use `fallback`
    (the prices from settings) so usage is never silently dropped.
    """
    if usage_time.tzinfo is None:
        raise ValueError("usage_time must be timezone-aware (UTC)")

    best_match: StoredRateCard | None = None
    for stored in stored_rate_cards:
        if stored.effective_from > usage_time:
            continue   # not valid yet
        if best_match is None or stored.effective_from > best_match.effective_from:
            best_match = stored

    if best_match is None:
        return fallback

    return RateCard(
        price_per_voice_minute=to_decimal(best_match.price_per_voice_minute),
        price_per_tool_call=to_decimal(best_match.price_per_tool_call),
        currency=best_match.currency,
        rate_card_id=best_match.rate_card_id,
    )
