"""Tests for the usage metering rate card."""

from decimal import Decimal

from shared.config import Settings
from services.usage_metering.pricing import RateCard


def make_rate_card(per_minute=0.05, per_tool_call=0.001) -> RateCard:
    settings = Settings(price_per_voice_minute=per_minute, price_per_tool_call=per_tool_call)
    return RateCard.from_settings(settings)


def test_two_minutes_of_voice_costs_two_minute_prices():
    charge = make_rate_card().price_voice_call(120)
    assert charge.usage_type == "voice_seconds"
    assert charge.quantity == Decimal(120)
    assert charge.total_cost == Decimal("0.100000")


def test_voice_unit_cost_is_price_per_second():
    charge = make_rate_card(per_minute=0.6).price_voice_call(1)
    assert charge.unit_cost == Decimal("0.01")


def test_tool_call_costs_fixed_price():
    charge = make_rate_card(per_tool_call=0.002).price_tool_call()
    assert charge.usage_type == "tool_call"
    assert charge.quantity == 1
    assert charge.unit_cost == Decimal("0.002")
    assert charge.total_cost == Decimal("0.002000")
