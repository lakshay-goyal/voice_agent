"""
StripePaymentProvider - charges invoices through Stripe's PaymentIntents API.

Locally it talks to `stripe-mock` (Stripe's official API mock); in production
the same class talks to https://api.stripe.com - only STRIPE_API_BASE and
STRIPE_API_KEY change.

One charge = ONE HTTP call:

    POST {stripe_api_base}/v1/payment_intents      (form-encoded, like Stripe expects)
        amount=1250 currency=usd confirm=true payment_method=pm_card_visa ...
    headers: Authorization: Bearer <key>, Idempotency-Key: <our key>

The Idempotency-Key header is what makes retries safe: Stripe remembers the
first answer for that key, so the reconcile job can call us again for a
payment whose outcome we never learned without charging the customer twice.

How Stripe's answer becomes our PaymentResult:
    2xx + status succeeded              -> succeeded
    2xx + status processing             -> pending  (the payment webhook tells us later)
    2xx + status requires_* / canceled  -> failed
    402 / card_error, 400, 404          -> failed   (retrying the same request cannot help)
    401, 403, 409, 429, 5xx, timeouts   -> raise PaymentProviderUnavailableError
                                           (payment stays pending, reconcile retries it)

The API key is a secret: it only ever goes into the Authorization header and
is never logged.
"""

from decimal import ROUND_HALF_UP, Decimal

import httpx

from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.billing.metrics import STRIPE_API_REQUESTS
from services.billing.payments.base import (
    PAYMENT_STATUS_FAILED,
    PAYMENT_STATUS_PENDING,
    PAYMENT_STATUS_SUCCEEDED,
    PaymentProvider,
    PaymentProviderUnavailableError,
    PaymentResult,
)

logger = get_logger(__name__)
tracer = get_tracer(__name__)

STRIPE_TIMEOUT_SECONDS = 10.0

# Stripe's built-in test card. A real integration would charge the payment
# method saved on the tenant's Stripe customer instead.
DEFAULT_PAYMENT_METHOD = "pm_card_visa"

# HTTP status codes that mean "Stripe could not answer right now, try again later".
RETRYABLE_STATUS_CODES = {401, 403, 409, 429}

# Longest error text we store on a payment row.
MAX_ERROR_LENGTH = 300


class StripePaymentProvider(PaymentProvider):
    """PaymentProvider that creates and confirms a Stripe PaymentIntent per charge."""

    def __init__(
        self,
        api_base: str,
        api_key: str,
        payment_method: str = DEFAULT_PAYMENT_METHOD,
        timeout_seconds: float = STRIPE_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not api_key:
            raise ValueError("STRIPE_API_KEY is required when PAYMENT_PROVIDER=stripe")
        self.api_base = api_base.rstrip("/")
        self.api_key = api_key
        self.payment_method = payment_method
        self.timeout_seconds = timeout_seconds
        self.transport = transport  # tests pass an httpx.MockTransport here

    async def charge(
        self,
        idempotency_key: str,
        account_id: str,
        amount: Decimal,
        currency: str,
        description: str,
    ) -> PaymentResult:
        if not idempotency_key:
            raise ValueError("idempotency_key is required")

        form_fields = build_payment_intent_form(
            idempotency_key, account_id, amount, currency, description, self.payment_method
        )
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Idempotency-Key": idempotency_key,
        }

        with tracer.start_as_current_span("stripe.create_payment_intent") as span:
            span.set_attribute("payment.amount_cents", form_fields["amount"])
            span.set_attribute("payment.currency", form_fields["currency"])
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds, transport=self.transport
                ) as client:
                    response = await client.post(
                        f"{self.api_base}/v1/payment_intents", data=form_fields, headers=headers
                    )
            except httpx.HTTPError as error:
                # Timeout or network problem: we do not know if Stripe charged. Retry later, same key.
                STRIPE_API_REQUESTS.labels("unavailable").inc()
                raise PaymentProviderUnavailableError(
                    f"Stripe unreachable: {type(error).__name__}"
                ) from error

            span.set_attribute("http.status_code", response.status_code)
            result = payment_result_from_response(response)
            STRIPE_API_REQUESTS.labels(result.status).inc()
            span.set_attribute("payment.status", result.status)

        logger.info(
            "stripe payment intent answered",
            extra={
                "provider_payment_id": result.provider_payment_id,
                "status": result.status,
                "http_status": response.status_code,
            },
        )
        return result


def amount_in_cents(amount: Decimal) -> int:
    """Stripe wants the smallest currency unit as a whole number: 12.50 -> 1250."""
    cents = (amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(cents)


def build_payment_intent_form(
    idempotency_key: str,
    account_id: str,
    amount: Decimal,
    currency: str,
    description: str,
    payment_method: str,
) -> dict:
    """The form fields of POST /v1/payment_intents (Stripe uses metadata[key] for nested fields)."""
    return {
        "amount": amount_in_cents(amount),
        "currency": currency.lower(),
        "confirm": "true",
        "payment_method": payment_method,
        "description": description,
        "metadata[account_id]": account_id,
        "metadata[idempotency_key]": idempotency_key,
    }


def map_payment_intent_status(stripe_status: str) -> str:
    """Stripe PaymentIntent status -> our payment status."""
    if stripe_status == "succeeded":
        return PAYMENT_STATUS_SUCCEEDED
    if stripe_status == "processing":
        return PAYMENT_STATUS_PENDING
    # requires_payment_method / requires_action / requires_confirmation / canceled ...:
    # the charge was attempted with confirm=true and did not go through.
    return PAYMENT_STATUS_FAILED


def payment_result_from_response(response: httpx.Response) -> PaymentResult:
    """Turn Stripe's HTTP answer into a PaymentResult, or raise if it is worth retrying."""
    status_code = response.status_code

    if status_code >= 500 or status_code in RETRYABLE_STATUS_CODES:
        raise PaymentProviderUnavailableError(f"Stripe answered HTTP {status_code}, will retry")

    body = read_json_object(response)

    if 200 <= status_code < 300:
        stripe_status = str(body.get("status", ""))
        our_status = map_payment_intent_status(stripe_status)
        error = None
        if our_status == PAYMENT_STATUS_FAILED:
            error = describe_failed_intent(stripe_status, body.get("last_payment_error"))
        return PaymentResult(our_status, body.get("id"), error)

    # Any other 4xx (402 card declined, 400 invalid request, 404 ...): sending the
    # same request again will give the same answer, so the payment has failed.
    error_details = body.get("error")
    if not isinstance(error_details, dict):
        error_details = {}
    provider_payment_id = None
    failed_intent = error_details.get("payment_intent")
    if isinstance(failed_intent, dict):
        provider_payment_id = failed_intent.get("id")
    return PaymentResult(
        PAYMENT_STATUS_FAILED, provider_payment_id, describe_stripe_error(error_details, status_code)
    )


def read_json_object(response: httpx.Response) -> dict:
    """Stripe always answers JSON; anything else is treated as an empty answer."""
    try:
        body = response.json()
    except ValueError:
        return {}
    if isinstance(body, dict):
        return body
    return {}


def describe_stripe_error(error_details: dict, status_code: int) -> str:
    """Short text like 'card_declined: Your card was declined.' for the payment row."""
    code = error_details.get("decline_code") or error_details.get("code") or error_details.get("type")
    if not code:
        code = f"http_{status_code}"
    message = error_details.get("message")
    if message:
        return f"{code}: {message}"[:MAX_ERROR_LENGTH]
    return str(code)[:MAX_ERROR_LENGTH]


def describe_failed_intent(stripe_status: str, last_payment_error: object) -> str:
    """Why a PaymentIntent that Stripe accepted did not succeed."""
    if isinstance(last_payment_error, dict):
        return describe_stripe_error(last_payment_error, 200)
    return f"payment_intent_{stripe_status or 'unknown_status'}"
