"""
BillingConsumer - turns rated usage into lines on the tenant's open invoice.

Diagram rule: "Billing consumes ONLY rated usage; avoid counting calls twice".
    - We listen to `usage.recorded` and nothing else. We never look at calls
      or tools directly, and we never re-price: the amount is the
      `total_cost` that usage metering already rated.
    - `billing_line_items` has UNIQUE (tenant_id, source_key), so the same
      usage can never be billed twice, even if usage.recorded is delivered
      twice or re-played from the dead-letter table.

After-call steps A4-A6 and step 28 during the call, per tool (ids from
docs/ARCHITECTURE_REVIEW.md section 8):
the new line updates the ledger for the next invoice, and we emit
`billing.usage.accrued` (amount + new invoice subtotal). A duplicate
usage.recorded adds no line, so it emits nothing.

Everything happens inside the base consumer's transaction (the
processed_events row, the invoice upsert, the line insert and the
billing.usage.accrued outbox row commit together).
"""

import asyncpg

from shared.config import Settings
from shared.database.connection import Database
from shared.events import BaseEventConsumer, DomainEvent, EventBus, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.billing import repository
from services.billing.accrual import build_usage_accrued_payload
from services.billing.invoicing import InvoiceCloser
from services.billing.metrics import BILLING_LINE_ITEMS
from services.billing.payments.factory import create_payment_provider
from services.billing.periods import billing_period_for
from services.billing.routes import build_jobs_router
from services.billing.schemas import RatedUsagePayload

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class CurrencyMismatchError(ValueError):
    """The usage is in a different currency than the tenant's open invoice."""


class DuplicateLineItemRaceError(RuntimeError):
    """
    Two workers billed the same usage at the same moment. Raising rolls back
    our invoice change; the retry then sees the existing line and skips it.
    """


class BillingConsumer(BaseEventConsumer):
    """Consumer group "billing": only `usage.recorded`."""

    consumer_name = "billing"
    interested_event_types = {EventType.USAGE_RECORDED}

    def __init__(self, database: Database, event_bus: EventBus, settings: Settings):
        super().__init__(database, event_bus, settings)
        self.invoice_closer = InvoiceCloser(database, create_payment_provider(settings), settings)
        # Served by run_worker on port 8080: the scheduler calls these jobs.
        self.http_router = build_jobs_router(self.invoice_closer)

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        usage = RatedUsagePayload.model_validate(event.payload)

        with tracer.start_as_current_span("billing.add_line_item") as span:
            span.set_attribute("tenant.id", event.tenant_id or "")
            span.set_attribute("usage.source_key", usage.source_key)

            if await repository.line_item_exists(connection, event.tenant_id, usage.source_key):
                span.set_attribute("billing.duplicate", True)
                BILLING_LINE_ITEMS.labels("duplicate").inc()
                logger.info("usage already billed", extra={"source_key": usage.source_key, "tenant_id": event.tenant_id})
                return

            period = billing_period_for(event.occurred_at)
            invoice = await repository.add_amount_to_open_invoice(
                connection, event.tenant_id, period.start, period.end, usage.currency, usage.total_cost
            )
            if invoice["currency"] != usage.currency:
                raise CurrencyMismatchError(
                    f"usage in {usage.currency} cannot go on invoice {invoice['id']} in {invoice['currency']}"
                )

            line_id = await repository.insert_line_item(
                connection,
                tenant_id=event.tenant_id,
                invoice_id=invoice["id"],
                usage_record_id=usage.usage_record_id,
                source_key=usage.source_key,
                usage_type=usage.usage_type,
                quantity=usage.quantity,
                unit=usage.unit,
                unit_cost=usage.unit_cost,
                amount=usage.total_cost,
                currency=usage.currency,
                rate_card_id=usage.rate_card_id,
                call_id=event.call_id,
                usage_event_id=event.event_id,
                occurred_at=event.occurred_at,
            )
            if line_id is None:
                raise DuplicateLineItemRaceError(f"line for {usage.source_key} was inserted concurrently")

            # Only a NEW line reaches this point, so the event is emitted once per line item.
            accrued_event = event.create_follow_up(
                EventType.BILLING_USAGE_ACCRUED,
                build_usage_accrued_payload(invoice, usage),
                self.settings.service_name,
            )
            await save_event_to_outbox(connection, accrued_event)

        BILLING_LINE_ITEMS.labels("added").inc()
        logger.info(
            "usage added to invoice",
            extra={"tenant_id": event.tenant_id, "invoice_id": str(invoice["id"]), "source_key": usage.source_key,
                   "amount": str(usage.total_cost), "currency": usage.currency},
        )
