"""
FakePaymentProvider - a local, deterministic payment provider.

Lets `docker compose up` (and the tests) run the whole billing flow with no
payment account. Its rules are simple and predictable:
    - a charge succeeds, unless
    - the account id contains "fail"          -> failed ("card_declined")
    - the amount is above `failure_limit`     -> failed ("amount_over_limit")
    - the same idempotency key always returns the SAME result and the SAME
      provider_payment_id (like a real provider's idempotency keys)

The provider_payment_id is derived from the idempotency key, so it is the
same even after the worker restarts and forgets its memory.
"""

import hashlib
from decimal import Decimal

from services.billing.payments.base import (
    PAYMENT_STATUS_FAILED,
    PAYMENT_STATUS_SUCCEEDED,
    PaymentProvider,
    PaymentResult,
)


class FakePaymentProvider(PaymentProvider):
    """In-memory payment provider for local runs and tests."""

    def __init__(self, failure_limit: Decimal = Decimal("1000")):
        self.failure_limit = failure_limit
        self.results_by_idempotency_key: dict[str, PaymentResult] = {}
        self.charge_count = 0   # how many NEW charges were made (tests use this)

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

        earlier_result = self.results_by_idempotency_key.get(idempotency_key)
        if earlier_result is not None:
            return earlier_result   # a retry: never charge twice

        provider_payment_id = make_fake_payment_id(idempotency_key)
        if "fail" in account_id:
            result = PaymentResult(PAYMENT_STATUS_FAILED, provider_payment_id, "card_declined")
        elif amount > self.failure_limit:
            result = PaymentResult(PAYMENT_STATUS_FAILED, provider_payment_id, "amount_over_limit")
        else:
            result = PaymentResult(PAYMENT_STATUS_SUCCEEDED, provider_payment_id, None)

        self.charge_count = self.charge_count + 1
        self.results_by_idempotency_key[idempotency_key] = result
        return result


def make_fake_payment_id(idempotency_key: str) -> str:
    digest = hashlib.sha256(idempotency_key.encode()).hexdigest()
    return "fakepay_" + digest[:20]
