"""Tests for the fake payment provider and its factory (services/billing/payments/)."""

import asyncio
from decimal import Decimal

import pytest

from services.billing.payments.factory import create_payment_provider
from services.billing.payments.fake_provider import FakePaymentProvider
from shared.config import Settings


def charge(provider: FakePaymentProvider, key: str, account: str = "acct_acme", amount: str = "12.50"):
    return asyncio.run(provider.charge(key, account, Decimal(amount), "USD", "Invoice test"))


def test_charge_succeeds():
    result = charge(FakePaymentProvider(), "invoice:1")
    assert result.status == "succeeded"
    assert result.provider_payment_id.startswith("fakepay_")
    assert result.error is None


def test_same_idempotency_key_returns_same_result_without_charging_again():
    provider = FakePaymentProvider()
    first = charge(provider, "invoice:1")
    second = charge(provider, "invoice:1", amount="99999")  # retry must not re-evaluate
    assert second == first
    assert provider.charge_count == 1


def test_payment_id_is_stable_across_restarts():
    assert (
        charge(FakePaymentProvider(), "invoice:7").provider_payment_id
        == charge(FakePaymentProvider(), "invoice:7").provider_payment_id
    )


def test_different_keys_get_different_payment_ids():
    provider = FakePaymentProvider()
    assert (
        charge(provider, "invoice:1").provider_payment_id != charge(provider, "invoice:2").provider_payment_id
    )


def test_account_containing_fail_is_declined():
    result = charge(FakePaymentProvider(), "invoice:1", account="acct_fail_demo")
    assert result.status == "failed"
    assert result.error == "card_declined"
    assert result.provider_payment_id is not None


def test_amount_over_limit_fails():
    provider = FakePaymentProvider(failure_limit=Decimal("10"))
    assert charge(provider, "invoice:1", amount="10.00").status == "succeeded"
    over = charge(provider, "invoice:2", amount="10.01")
    assert over.status == "failed"
    assert over.error == "amount_over_limit"


def test_empty_idempotency_key_is_rejected():
    with pytest.raises(ValueError):
        charge(FakePaymentProvider(), "")


def test_factory_builds_fake_provider_with_limit():
    provider = create_payment_provider(Settings(payment_provider="fake", payment_fake_failure_limit=5))
    assert isinstance(provider, FakePaymentProvider)
    assert provider.failure_limit == Decimal("5")


def test_factory_rejects_unknown_provider():
    with pytest.raises(ValueError):
        create_payment_provider(Settings(payment_provider="nope"))
