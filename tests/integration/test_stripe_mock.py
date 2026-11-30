"""
StripePaymentProvider against the real stripe-mock container (localhost:12111).

Skipped when stripe-mock is not running:  docker compose up -d stripe-mock
"""

import asyncio
from decimal import Decimal

import httpx
import pytest

from services.billing.payments.base import PaymentProviderUnavailableError
from services.billing.payments.stripe_provider import StripePaymentProvider

STRIPE_MOCK_URL = "http://localhost:12111"


def stripe_mock_is_running() -> bool:
    try:
        httpx.get(
            f"{STRIPE_MOCK_URL}/v1/payment_intents", headers={"Authorization": "Bearer sk_test_x"}, timeout=2
        )
    except httpx.HTTPError:
        return False
    return True


pytestmark = pytest.mark.skipif(not stripe_mock_is_running(), reason="stripe-mock is not running on :12111")


def test_charge_creates_a_payment_intent():
    provider = StripePaymentProvider(api_base=STRIPE_MOCK_URL, api_key="sk_test_local")
    result = asyncio.run(
        provider.charge("it-test-key-1", "acct_acme", Decimal("12.50"), "USD", "Integration test")
    )

    assert result.provider_payment_id.startswith("pi_")
    # Our compose stack loads infra/stripe-mock/fixtures.json (status "succeeded"); a bare
    # stripe-mock returns its bundled fixture ("requires_payment_method" -> failed).
    assert result.status in ("succeeded", "failed")


def test_bad_api_key_is_retryable_not_failed():
    """A wrong key is our configuration problem: the payment must stay pending, not fail."""
    provider = StripePaymentProvider(api_base=STRIPE_MOCK_URL, api_key="not-a-stripe-key")
    with pytest.raises(PaymentProviderUnavailableError):
        asyncio.run(provider.charge("it-test-key-2", "acct_acme", Decimal("12.50"), "USD", "x"))
