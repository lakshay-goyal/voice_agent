"""Tests for invoice money math and payment status rules (services/billing/)."""

from decimal import Decimal

import pytest

from services.billing.invoice_totals import (
    calculate_invoice_totals,
    needs_payment,
    parse_money,
    round_for_payment,
)
from services.billing.payments.status import invoice_status_for_payment, payment_transition_allowed
from services.billing.schemas import RatedUsagePayload


def test_totals_are_exact_and_rounded_once():
    # Three lines of 0.001 + 0.004 = 0.007 -> rounds to 0.01 once, not 0.00 per line.
    totals = calculate_invoice_totals([Decimal("0.001"), Decimal("0.002"), Decimal("0.004")])
    assert totals.subtotal == Decimal("0.007000")
    assert totals.total_amount == Decimal("0.01")
    assert totals.line_count == 3


def test_float_noise_does_not_appear():
    totals = calculate_invoice_totals([parse_money(0.1), parse_money(0.2)])
    assert totals.subtotal == Decimal("0.300000")


def test_round_half_up():
    assert round_for_payment(Decimal("0.005")) == Decimal("0.01")
    assert round_for_payment(Decimal("0.004999")) == Decimal("0.00")
    assert round_for_payment(Decimal("12.345")) == Decimal("12.35")


def test_empty_invoice_totals_zero():
    totals = calculate_invoice_totals([])
    assert totals.total_amount == Decimal("0.00")
    assert totals.line_count == 0
    assert not needs_payment(totals.total_amount)


def test_zero_rounded_invoice_needs_no_payment():
    assert not needs_payment(calculate_invoice_totals([Decimal("0.001")]).total_amount)
    assert needs_payment(Decimal("0.01"))


def test_parse_money_rejects_nan():
    with pytest.raises(ValueError):
        parse_money("NaN")


def test_rated_usage_payload_accepts_strings_and_floats():
    usage = RatedUsagePayload.model_validate(
        {
            "usage_record_id": 5,
            "source_key": "voice:abc",
            "usage_type": "voice_seconds",
            "quantity": "90",
            "unit": "second",
            "unit_cost": 0.000833,
            "total_cost": "0.075000",
            "currency": "USD",
            "rate_card_id": None,
        }
    )
    assert usage.total_cost == Decimal("0.075000")
    assert usage.unit_cost == Decimal("0.000833")


def test_rated_usage_payload_rejects_negative_cost():
    with pytest.raises(ValueError):
        RatedUsagePayload.model_validate(
            {
                "source_key": "tool:x",
                "usage_type": "tool_call",
                "quantity": 1,
                "unit_cost": "0.001",
                "total_cost": "-1",
                "currency": "USD",
            }
        )


def test_payment_transitions():
    assert payment_transition_allowed("pending", "succeeded")
    assert payment_transition_allowed("pending", "failed")
    assert payment_transition_allowed("failed", "succeeded")
    assert not payment_transition_allowed("succeeded", "failed")
    assert not payment_transition_allowed("succeeded", "succeeded")
    assert not payment_transition_allowed("failed", "failed")


def test_invoice_follows_payment():
    assert invoice_status_for_payment("succeeded") == "paid"
    assert invoice_status_for_payment("failed") == "payment_failed"
    with pytest.raises(ValueError):
        invoice_status_for_payment("pending")
