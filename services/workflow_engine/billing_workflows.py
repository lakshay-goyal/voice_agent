"""
Billing workflow: `payment.failed` -> e-mail to the tenant's billing contact.

Billing itself only records the failed payment. 'failed' is a final answer of the
payment provider and is NOT charged again: the `reconcile_payments` scheduler job
only repeats 'pending' payments (no answer yet). So a human has to act. Telling
that human is a separate concern, so it lives here as a workflow and goes out
through the notification service like every other message.
"""

import asyncpg

from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger

from services.workflow_engine import repository
from services.workflow_engine.metrics import WORKFLOW_NOTIFICATIONS_REQUESTED
from services.workflow_engine.workflow_context import WorkflowContext

logger = get_logger(__name__)


def build_payment_failed_email(payload: dict) -> dict:
    """The notification.requested payload (without recipient) for a failed payment. Pure function."""
    invoice_id = payload.get("invoice_id") or "unknown"
    amount = payload.get("amount", "?")
    currency = payload.get("currency", "")
    error = payload.get("error") or "the payment provider declined the charge"
    body = (
        f"We could not collect the payment of {amount} {currency} for invoice {invoice_id}.\n"
        f"Reason: {error}\n\n"
        "We will not try this charge again automatically. "
        "Please check the payment method on file and contact us to settle the invoice."
    )
    return {
        "channel": "email",
        "subject": f"Payment failed for invoice {invoice_id}",
        "body": body,
        "template": "payment_failed_email",
    }


async def handle_payment_failed(
    event: DomainEvent, connection: asyncpg.Connection, context: WorkflowContext
) -> str:
    billing_email = await repository.find_tenant_billing_email(connection, event.tenant_id)
    if not billing_email:
        logger.warning(
            "tenant has no billing e-mail, cannot report failed payment", extra={"tenant_id": event.tenant_id}
        )
        return "skipped_no_billing_email"

    notification_payload = build_payment_failed_email(event.payload)
    notification_payload["recipient"] = billing_email
    notification_event = event.create_follow_up(
        EventType.NOTIFICATION_REQUESTED, notification_payload, context.source_service
    )
    await save_event_to_outbox(connection, notification_event)

    WORKFLOW_NOTIFICATIONS_REQUESTED.labels(channel="email").inc()
    logger.info(
        "payment failed e-mail requested",
        extra={
            "event_id": event.event_id,
            "tenant_id": event.tenant_id,
            "payment_id": event.payload.get("payment_id"),
        },
    )
    return "notification_requested"
