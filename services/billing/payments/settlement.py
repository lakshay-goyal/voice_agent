"""
Payment settlement - record the provider's final answer for one payment.

Used by BOTH:
    - the billing worker, right after it called the provider (or on reconcile)
    - the API's payment webhook (`POST /webhooks/payments`)

so there is exactly one place that decides how a payment, its invoice and
the payment.succeeded / payment.failed event change together.

Must be called INSIDE a transaction: the payment row, the invoice status and
the event in the outbox are committed together (or not at all).
"""

from dataclasses import dataclass

import asyncpg

from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger

from services.billing import repository
from services.billing.payments.base import PAYMENT_STATUS_SUCCEEDED
from services.billing.payments.status import invoice_status_for_payment, payment_transition_allowed

logger = get_logger(__name__)


@dataclass(frozen=True)
class SettlementRequest:
    """The provider's answer for one of our payments."""

    tenant_id: str
    payment_id: str
    new_status: str  # "succeeded" | "failed"
    provider_payment_id: str | None
    error: str | None
    source_service: str
    causation_id: str | None = None  # the event (if any) that led to this settlement


async def settle_payment(connection: asyncpg.Connection, request: SettlementRequest) -> DomainEvent | None:
    """
    Apply the result. Returns the event that was saved, or None when nothing
    changed (unknown payment, or the change is not allowed, e.g. a duplicate
    or late webhook for a payment that already succeeded).
    """
    payment = await repository.lock_payment(connection, request.tenant_id, request.payment_id)
    if payment is None:
        logger.warning(
            "payment to settle not found",
            extra={"payment_id": str(request.payment_id), "tenant_id": str(request.tenant_id)},
        )
        return None

    if not payment_transition_allowed(payment["status"], request.new_status):
        logger.info(
            "payment status change ignored",
            extra={
                "payment_id": str(request.payment_id),
                "current_status": payment["status"],
                "requested_status": request.new_status,
            },
        )
        return None

    await repository.update_payment_result(
        connection,
        request.tenant_id,
        request.payment_id,
        request.new_status,
        request.provider_payment_id,
        request.error,
    )
    await repository.set_invoice_status(
        connection, request.tenant_id, payment["invoice_id"], invoice_status_for_payment(request.new_status)
    )

    if request.new_status == PAYMENT_STATUS_SUCCEEDED:
        event_type = EventType.PAYMENT_SUCCEEDED
    else:
        event_type = EventType.PAYMENT_FAILED

    payload = {
        "payment_id": str(payment["id"]),
        "invoice_id": str(payment["invoice_id"]),
        "amount": str(payment["amount"]),
        "currency": payment["currency"],
        "provider_payment_id": request.provider_payment_id or payment["provider_payment_id"],
    }
    if request.error:
        payload["error"] = request.error

    payment_event = DomainEvent(
        event_type=event_type,
        source_service=request.source_service,
        tenant_id=str(request.tenant_id),
        correlation_id=str(payment["invoice_id"]),  # all events of one invoice share a correlation id
        causation_id=request.causation_id,
        payload=payload,
    )
    await save_event_to_outbox(connection, payment_event)
    logger.info(
        "payment settled",
        extra={
            "payment_id": str(payment["id"]),
            "status": request.new_status,
            "tenant_id": str(request.tenant_id),
        },
    )
    return payment_event
