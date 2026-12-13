"""Tests for StripePaymentProvider (services/billing/payments/stripe_provider.py) using httpx.MockTransport."""

import asyncio
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest

from services.billing.payments.base import PaymentProviderUnavailableError
from services.billing.payments.factory import create_payment_provider
from services.billing.payments.stripe_provider import StripePaymentProvider, amount_in_cents
from shared.config import Settings


class RecordingStripe:
    """A fake Stripe endpoint: remembers every request and answers with a fixed response."""

    def __init__(
        self, status_code: int = 200, body: dict | None = None, raise_error: Exception | None = None
    ):
        self.status_code = status_code
        self.body = body if body is not None else {"id": "pi_123", "status": "succeeded"}
        self.raise_error = raise_error
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.raise_error is not None:
            raise self.raise_error
        return httpx.Response(self.status_code, json=self.body)


def make_provider(stripe: RecordingStripe) -> StripePaymentProvider:
    return StripePaymentProvider(
        api_base="http://stripe.test/",
        api_key="sk_test_secret",
        transport=httpx.MockTransport(stripe.handle),
    )


def charge(provider: StripePaymentProvider, amount: str = "12.50", key: str = "invoice:abc"):
    return asyncio.run(provider.charge(key, "acct_acme", Decimal(amount), "USD", "Invoice abc"))


def test_request_shape_headers_and_idempotency_key():
    stripe = RecordingStripe()
    charge(make_provider(stripe))

    request = stripe.requests[0]
    assert request.method == "POST"
    assert str(request.url) == "http://stripe.test/v1/payment_intents"
    assert request.headers["Authorization"] == "Bearer sk_test_secret"
    assert request.headers["Idempotency-Key"] == "invoice:abc"
    assert request.headers["Content-Type"] == "application/x-www-form-urlencoded"

    form = parse_qs(request.content.decode())
    assert form["amount"] == ["1250"]
    assert form["currency"] == ["usd"]
    assert form["confirm"] == ["true"]
    assert form["payment_method"] == ["pm_card_visa"]
    assert form["description"] == ["Invoice abc"]
    assert form["metadata[account_id]"] == ["acct_acme"]
    assert form["metadata[idempotency_key]"] == ["invoice:abc"]


def test_same_idempotency_key_is_sent_on_retry():
    stripe = RecordingStripe()
    provider = make_provider(stripe)
    charge(provider, key="invoice:retry")
    charge(provider, key="invoice:retry")
    keys = [request.headers["Idempotency-Key"] for request in stripe.requests]
    assert keys == ["invoice:retry", "invoice:retry"]


def test_amount_is_converted_to_whole_cents():
    assert amount_in_cents(Decimal("12.50")) == 1250
    assert amount_in_cents(Decimal("0.01")) == 1
    assert amount_in_cents(Decimal("3")) == 300
    assert amount_in_cents(Decimal("1.005")) == 101


def test_succeeded_status_maps_to_succeeded():
    result = charge(make_provider(RecordingStripe(body={"id": "pi_ok", "status": "succeeded"})))
    assert result.status == "succeeded"
    assert result.provider_payment_id == "pi_ok"
    assert result.error is None


def test_processing_status_maps_to_pending():
    result = charge(make_provider(RecordingStripe(body={"id": "pi_wait", "status": "processing"})))
    assert result.status == "pending"
    assert result.provider_payment_id == "pi_wait"


@pytest.mark.parametrize("stripe_status", ["requires_payment_method", "requires_action", "canceled"])
def test_requires_and_canceled_statuses_map_to_failed(stripe_status):
    body = {"id": "pi_no", "status": stripe_status, "last_payment_error": None}
    result = charge(make_provider(RecordingStripe(body=body)))
    assert result.status == "failed"
    assert result.provider_payment_id == "pi_no"
    assert stripe_status in result.error


def test_card_error_maps_to_failed_with_message():
    body = {
        "error": {
            "type": "card_error",
            "code": "card_declined",
            "decline_code": "insufficient_funds",
            "message": "Your card has insufficient funds.",
            "payment_intent": {"id": "pi_declined", "status": "requires_payment_method"},
        }
    }
    result = charge(make_provider(RecordingStripe(status_code=402, body=body)))
    assert result.status == "failed"
    assert result.provider_payment_id == "pi_declined"
    assert result.error == "insufficient_funds: Your card has insufficient funds."


def test_invalid_request_maps_to_failed():
    body = {"error": {"type": "invalid_request_error", "message": "Invalid currency: xyz"}}
    result = charge(make_provider(RecordingStripe(status_code=400, body=body)))
    assert result.status == "failed"
    assert result.provider_payment_id is None
    assert "Invalid currency" in result.error


@pytest.mark.parametrize("status_code", [500, 502, 503, 429, 401, 409])
def test_server_errors_and_rate_limits_are_retryable(status_code):
    stripe = RecordingStripe(status_code=status_code, body={"error": {"type": "api_error"}})
    with pytest.raises(PaymentProviderUnavailableError):
        charge(make_provider(stripe))


def test_timeout_is_retryable():
    stripe = RecordingStripe(raise_error=httpx.ReadTimeout("too slow"))
    with pytest.raises(PaymentProviderUnavailableError) as error_info:
        charge(make_provider(stripe))
    assert "sk_test_secret" not in str(error_info.value)


def test_api_key_is_required():
    with pytest.raises(ValueError):
        StripePaymentProvider(api_base="http://stripe.test", api_key="")


def test_factory_builds_stripe_provider():
    settings = Settings(
        payment_provider="stripe", stripe_api_base="http://stripe.test", stripe_api_key="sk_x"
    )
    provider = create_payment_provider(settings)
    assert isinstance(provider, StripePaymentProvider)
    assert provider.api_base == "http://stripe.test"
