"""
create_payment_provider(settings) - picks the payment provider named in PAYMENT_PROVIDER.

    PAYMENT_PROVIDER=fake   -> FakePaymentProvider   (in memory, for tests and offline runs)
    PAYMENT_PROVIDER=stripe -> StripePaymentProvider (stripe-mock locally, api.stripe.com in production)
"""

from decimal import Decimal

from shared.config import Settings

from services.billing.payments.base import PaymentProvider
from services.billing.payments.fake_provider import FakePaymentProvider
from services.billing.payments.stripe_provider import StripePaymentProvider

SUPPORTED_PAYMENT_PROVIDERS = ("fake", "stripe")


def create_payment_provider(settings: Settings) -> PaymentProvider:
    provider_name = settings.payment_provider.lower()
    if provider_name == "fake":
        return FakePaymentProvider(failure_limit=Decimal(str(settings.payment_fake_failure_limit)))
    if provider_name == "stripe":
        return StripePaymentProvider(api_base=settings.stripe_api_base, api_key=settings.stripe_api_key)
    raise ValueError(
        f"Unknown PAYMENT_PROVIDER: {settings.payment_provider!r} (supported: {SUPPORTED_PAYMENT_PROVIDERS})"
    )
