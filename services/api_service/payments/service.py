"""
PaymentWebhookHandler - applies a payment provider webhook ("business envelope").

Diagram: "Provider webhooks (including ... payments) enter the Application API".

In ONE transaction:
    1. tenant from tenant_integrations(provider='payment', account_id)  (trusted)
    2. save the webhook to the inbox (dedupe key "payment:<event_id>")
       -> a provider retry of the same webhook is acknowledged but not re-applied
    3. find OUR payment by (tenant_id, provider_payment_id)
    4. settle it: payment status + invoice status + payment.succeeded/failed
       event (shared with the billing worker, services/billing/payments/settlement.py)
"""

from dataclasses import dataclass

from shared.config import Settings
from shared.database.connection import Database
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.api_service.payments import repository
from services.api_service.payments.metrics import API_PAYMENT_WEBHOOKS
from services.api_service.payments.schemas import PaymentWebhook
from services.api_service.webhooks.inbox import save_to_inbox
from services.billing import repository as billing_repository
from services.billing.payments.base import PAYMENT_STATUS_FAILED, PAYMENT_STATUS_SUCCEEDED
from services.billing.payments.settlement import SettlementRequest, settle_payment

logger = get_logger(__name__)
tracer = get_tracer(__name__)

PAYMENT_PROVIDER_NAME = "payment"


class UnknownPaymentAccountError(Exception):
    """The webhook names a payment account that no tenant owns."""


@dataclass(frozen=True)
class PaymentWebhookOutcome:
    """Tell the HTTP layer whether a payment update was applied or skipped."""

    outcome: str  # settled | duplicate | ignored | unknown_payment


class PaymentWebhookHandler:
    """Turns one verified payment webhook into a payment status change + event."""

    def __init__(self, database: Database, settings: Settings):
        self.database = database
        self.settings = settings

    async def handle(self, webhook: PaymentWebhook, raw_payload: dict) -> PaymentWebhookOutcome:
        with tracer.start_as_current_span("payment_webhook.handle") as span:
            span.set_attribute("webhook.type", webhook.type)

            async with self.database.transaction() as connection:
                tenant_id = await repository.find_tenant_by_payment_account(connection, webhook.account_id)
                if tenant_id is None:
                    API_PAYMENT_WEBHOOKS.labels("unknown_account").inc()
                    raise UnknownPaymentAccountError("unknown payment account")
                span.set_attribute("tenant.id", str(tenant_id))

                is_new = await save_to_inbox(
                    connection,
                    provider_event_key=f"payment:{webhook.event_id}",
                    message_type=webhook.type,
                    raw_payload=raw_payload,
                    tenant_id=tenant_id,
                    provider=PAYMENT_PROVIDER_NAME,
                )
                if not is_new:
                    return self._finish("duplicate", tenant_id, webhook)

                payment_id = await billing_repository.find_payment_id_by_provider_id(
                    connection, tenant_id, webhook.data.provider_payment_id
                )
                if payment_id is None:
                    # Kept in the inbox for investigation; nothing to change.
                    return self._finish("unknown_payment", tenant_id, webhook)

                if webhook.type == "payment.succeeded":
                    new_status = PAYMENT_STATUS_SUCCEEDED
                else:
                    new_status = PAYMENT_STATUS_FAILED

                saved_event = await settle_payment(
                    connection,
                    SettlementRequest(
                        tenant_id=str(tenant_id),
                        payment_id=str(payment_id),
                        new_status=new_status,
                        provider_payment_id=webhook.data.provider_payment_id,
                        error=webhook.data.error,
                        source_service=self.settings.service_name,
                    ),
                )

            if saved_event is None:
                return self._finish("ignored", tenant_id, webhook)
            return self._finish("settled", tenant_id, webhook)

    def _finish(self, outcome: str, tenant_id, webhook: PaymentWebhook) -> PaymentWebhookOutcome:
        API_PAYMENT_WEBHOOKS.labels(outcome).inc()
        logger.info(
            "payment webhook handled",
            extra={"outcome": outcome, "tenant_id": str(tenant_id), "webhook_type": webhook.type},
        )
        return PaymentWebhookOutcome(outcome=outcome)
