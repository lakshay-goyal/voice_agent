"""Tests for tenant rate card selection (services/usage_metering/rate_card.py)."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from services.usage_metering.pricing import RateCard
from services.usage_metering.rate_card import StoredRateCard, select_effective_rate_card

FALLBACK = RateCard(
    price_per_voice_minute=Decimal("0.10"), price_per_tool_call=Decimal("0.01"), currency="USD"
)


def make_stored(card_id: str, per_minute: str, per_tool: str, effective_from: datetime) -> StoredRateCard:
    return StoredRateCard(
        rate_card_id=card_id,
        currency="USD",
        price_per_voice_minute=Decimal(per_minute),
        price_per_tool_call=Decimal(per_tool),
        effective_from=effective_from,
    )


JANUARY = datetime(2026, 1, 1, tzinfo=timezone.utc)
JUNE = datetime(2026, 6, 1, tzinfo=timezone.utc)


def test_no_rate_cards_uses_fallback():
    chosen = select_effective_rate_card([], datetime(2026, 3, 1, tzinfo=timezone.utc), FALLBACK)
    assert chosen == FALLBACK
    assert chosen.rate_card_id is None


def test_newest_valid_card_wins():
    cards = [make_stored("old", "0.05", "0.001", JANUARY), make_stored("new", "0.04", "0.002", JUNE)]
    chosen = select_effective_rate_card(cards, datetime(2026, 7, 1, tzinfo=timezone.utc), FALLBACK)
    assert chosen.rate_card_id == "new"
    assert chosen.price_per_voice_minute == Decimal("0.04")


def test_future_card_is_not_used_yet():
    cards = [make_stored("old", "0.05", "0.001", JANUARY), make_stored("new", "0.04", "0.002", JUNE)]
    chosen = select_effective_rate_card(cards, datetime(2026, 3, 1, tzinfo=timezone.utc), FALLBACK)
    assert chosen.rate_card_id == "old"


def test_only_future_cards_falls_back():
    cards = [make_stored("new", "0.04", "0.002", JUNE)]
    chosen = select_effective_rate_card(cards, datetime(2026, 3, 1, tzinfo=timezone.utc), FALLBACK)
    assert chosen == FALLBACK


def test_card_is_valid_from_its_exact_start():
    cards = [make_stored("new", "0.04", "0.002", JUNE)]
    assert select_effective_rate_card(cards, JUNE, FALLBACK).rate_card_id == "new"


def test_naive_usage_time_is_rejected():
    with pytest.raises(ValueError):
        select_effective_rate_card([], datetime(2026, 3, 1), FALLBACK)


def test_charge_carries_rate_card_currency_and_unit():
    cards = [make_stored("globex", "0.04", "0.002", JANUARY)]
    rate_card = select_effective_rate_card(cards, JUNE, FALLBACK)

    voice = rate_card.price_voice_call(90)
    assert voice.total_cost == Decimal("0.060000")
    assert voice.unit == "second"
    assert voice.currency == "USD"
    assert voice.rate_card_id == "globex"

    tool = rate_card.price_tool_call()
    assert tool.total_cost == Decimal("0.002000")
    assert tool.unit == "call"
