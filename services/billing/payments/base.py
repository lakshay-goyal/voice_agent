"""
PaymentProvider - the interface every payment provider implements.

The diagram says "Payment provider - Provider TBD". Billing therefore only
talks to this interface; the real provider (Stripe, Adyen, ...) can be added
later as a new class next to FakePaymentProvider without touching billing.

IDEMPOTENCY: `idempotency_key` is sent with every charge. Calling charge()
again with the same key must NOT charge the customer again; the provider
returns the result of the first attempt instead. This is what makes it safe
for the reconcile job to retry a payment whose outcome we never learned.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal

PAYMENT_STATUS_PENDING = "pending"
PAYMENT_STATUS_SUCCEEDED = "succeeded"
PAYMENT_STATUS_FAILED = "failed"


@dataclass(frozen=True)
class PaymentResult:
    """What the provider told us about one charge."""

    status: str                        # "succeeded" | "failed" | "pending"
    provider_payment_id: str | None
    error: str | None = None


class PaymentProviderUnavailableError(Exception):
    """
    The provider could not give us an answer right now (timeout, network error,
    5xx, rate limit, bad credentials). The charge may or may not have happened,
    so the payment must stay "pending": the reconcile job retries it later with
    the SAME idempotency key, and the provider then returns the first result.
    """


class PaymentProvider(ABC):
    """Charges a tenant's payment account."""

    @abstractmethod
    async def charge(
        self,
        idempotency_key: str,
        account_id: str,
        amount: Decimal,
        currency: str,
        description: str,
    ) -> PaymentResult:
        """Charge `amount` once. Raises an exception only if the provider could not be reached."""
