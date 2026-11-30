"""Finalize monthly invoices, then delegate their charges to PaymentCharger.

Invoice totals, a pending payment and their outbox events commit together.
The provider call runs after that commit; settlement uses a second transaction.
Uncertain results stay pending for PaymentCharger to retry with the same key.

Forcing the current period closes its invoice early. Later usage for that
month goes to a new open invoice (the partial unique index in migration 008).
"""

from datetime import datetime, timezone

from shared.config import Settings
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.billing import repository
from services.billing.invoice_totals import InvoiceTotals, calculate_invoice_totals, needs_payment
from services.billing.metrics import BILLING_INVOICED_AMOUNT, BILLING_INVOICES_FINALIZED
from services.billing.payments.base import PaymentProvider
from services.billing.payments.payment_charger import (
    OUTCOME_FAILED,
    OUTCOME_SUCCEEDED,
    PaymentCharger,
    PaymentToCharge,
    payment_idempotency_key,
)
from services.billing.payments.status import INVOICE_STATUS_FINALIZED, INVOICE_STATUS_PAID
from services.billing.schemas import CloseBillingPeriodSummary, ReconcilePaymentsSummary

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class InvoiceCloser:
    """Finalize invoices atomically, then delegate their charges to PaymentCharger."""

    def __init__(self, database: Database, payment_provider: PaymentProvider, settings: Settings) -> None:
        self.database = database
        self.payment_provider = payment_provider
        self.payment_charger = PaymentCharger(database, payment_provider, settings)
        self.settings = settings

    # ------------------------------------------------------------------
    # Job 1: close billing periods
    # ------------------------------------------------------------------
    async def close_billing_period(self, force_current_period: bool) -> CloseBillingPeriodSummary:
        summary = CloseBillingPeriodSummary()
        with tracer.start_as_current_span("billing.close_billing_period") as span:
            span.set_attribute("billing.force_current_period", force_current_period)

            if force_current_period:
                period_ended_before = None  # every open invoice
            else:
                period_ended_before = datetime.now(timezone.utc)
            invoices = await repository.list_invoices_ready_to_close(self.database, period_ended_before)

            for invoice in invoices:
                payment_to_charge, was_finalized = await self._finalize_invoice(
                    invoice["tenant_id"], invoice["id"]
                )
                if not was_finalized:
                    summary.invoices_skipped = summary.invoices_skipped + 1
                    continue

                summary.invoices_finalized = summary.invoices_finalized + 1
                if payment_to_charge is None:
                    summary.zero_amount_invoices = summary.zero_amount_invoices + 1
                    continue

                outcome = await self._charge(payment_to_charge)
                if outcome == OUTCOME_SUCCEEDED:
                    summary.payments_succeeded = summary.payments_succeeded + 1
                elif outcome == OUTCOME_FAILED:
                    summary.payments_failed = summary.payments_failed + 1
                else:
                    summary.payments_pending = summary.payments_pending + 1

            span.set_attribute("billing.invoices_finalized", summary.invoices_finalized)

        logger.info("billing period closed", extra=summary.model_dump())
        return summary

    async def _finalize_invoice(self, tenant_id, invoice_id) -> tuple[PaymentToCharge | None, bool]:
        """
        Transaction 1. Returns (payment to charge or None, whether the invoice was finalized).
        """
        async with self.database.transaction() as connection:
            invoice = await repository.lock_open_invoice(connection, tenant_id, invoice_id)
            if invoice is None:
                return None, False  # another run closed it already

            line_amounts = await repository.list_line_amounts(connection, tenant_id, invoice_id)
            if not line_amounts:
                return None, False

            totals = calculate_invoice_totals(line_amounts)
            invoice_needs_payment = needs_payment(totals.total_amount)
            finalized_event = await self._save_finalized_invoice(
                connection, tenant_id, invoice_id, invoice, totals, invoice_needs_payment
            )
            if not invoice_needs_payment:
                return None, True

            payment_to_charge = await self._create_payment_for_invoice(
                connection, tenant_id, invoice_id, invoice, totals, finalized_event
            )
        return payment_to_charge, True

    async def _save_finalized_invoice(
        self, connection, tenant_id, invoice_id, invoice, totals: InvoiceTotals, invoice_needs_payment: bool
    ) -> DomainEvent:
        """Invoice -> 'finalized' (or 'paid' when there is nothing to charge) + invoice.finalized in the outbox."""
        if invoice_needs_payment:
            new_status = INVOICE_STATUS_FINALIZED
        else:
            new_status = INVOICE_STATUS_PAID  # nothing to charge
        await repository.finalize_invoice(connection, tenant_id, invoice_id, totals, new_status)

        finalized_event = DomainEvent(
            event_type=EventType.INVOICE_FINALIZED,
            source_service=self.settings.service_name,
            tenant_id=str(tenant_id),
            correlation_id=str(invoice_id),
            payload={
                "invoice_id": str(invoice_id),
                "period_start": invoice["period_start"].isoformat(),
                "period_end": invoice["period_end"].isoformat(),
                "total_amount": str(totals.total_amount),
                "currency": invoice["currency"],
                "line_count": totals.line_count,
            },
        )
        await save_event_to_outbox(connection, finalized_event)

        BILLING_INVOICES_FINALIZED.labels(str(invoice_needs_payment).lower()).inc()
        BILLING_INVOICED_AMOUNT.labels(invoice["currency"]).inc(float(totals.total_amount))
        logger.info(
            "invoice finalized",
            extra={
                "tenant_id": str(tenant_id),
                "invoice_id": str(invoice_id),
                "total_amount": str(totals.total_amount),
                "line_count": totals.line_count,
            },
        )
        return finalized_event

    async def _create_payment_for_invoice(
        self, connection, tenant_id, invoice_id, invoice, totals: InvoiceTotals, finalized_event: DomainEvent
    ) -> PaymentToCharge | None:
        """INSERT the 'pending' payment + payment.initiated in the outbox. None if the payment already exists."""
        idempotency_key = payment_idempotency_key(invoice_id)
        payment_id = await repository.insert_payment(
            connection, tenant_id, invoice_id, totals.total_amount, invoice["currency"], idempotency_key
        )
        if payment_id is None:
            # Cannot normally happen (an invoice is finalized once); the reconcile job owns it.
            logger.warning("payment for invoice already exists", extra={"invoice_id": str(invoice_id)})
            return None

        initiated_event = finalized_event.create_follow_up(
            EventType.PAYMENT_INITIATED,
            {
                "payment_id": str(payment_id),
                "invoice_id": str(invoice_id),
                "amount": str(totals.total_amount),
                "currency": invoice["currency"],
            },
            self.settings.service_name,
        )
        await save_event_to_outbox(connection, initiated_event)

        return PaymentToCharge(
            payment_id=str(payment_id),
            tenant_id=str(tenant_id),
            invoice_id=str(invoice_id),
            amount=totals.total_amount,
            currency=invoice["currency"],
            idempotency_key=idempotency_key,
            causation_id=initiated_event.event_id,
        )

    async def reconcile_payments(self) -> ReconcilePaymentsSummary:
        """Keep the existing job entry point while PaymentCharger owns retries."""
        return await self.payment_charger.reconcile_payments()

    async def _charge(self, payment: PaymentToCharge) -> str:
        """Delegate provider calls after the invoice transaction has committed."""
        return await self.payment_charger.charge(payment)
