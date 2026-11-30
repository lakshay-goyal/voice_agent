"""
InvoiceCloser - finalizes invoices and charges them ("Invoice / payment").

close_billing_period(force_current_period):
    For every OPEN invoice whose month has ended (or every open invoice when
    forced, used by the demo) and that has lines:

    Transaction 1 (no network calls inside):
        invoice -> 'finalized' with totals recomputed from its lines
        INSERT payment 'pending' with idempotency_key "invoice:<invoice_id>"
        events invoice.finalized + payment.initiated  (outbox)
    Then, OUTSIDE any transaction, call the payment provider.
        WHY: a slow provider must not keep database rows locked.
    Transaction 2:
        payment -> succeeded | failed, invoice -> paid | payment_failed,
        event payment.succeeded | payment.failed  (see payments/settlement.py)

    If the worker crashes between the two transactions, or the provider
    cannot be reached, the payment simply stays 'pending'.

reconcile_payments():
    Retries 'pending' payments untouched for a minute with the SAME
    idempotency key, so the provider returns the original result instead of
    charging twice.

Forced close of the CURRENT month: the invoice is finalized early. Usage that
arrives later for the same month goes to a NEW open invoice (the unique index
only allows one OPEN invoice per tenant + period, see migration 008).
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from shared.config import Settings
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.billing import repository
from services.billing.invoice_totals import InvoiceTotals, calculate_invoice_totals, needs_payment
from services.billing.metrics import BILLING_INVOICED_AMOUNT, BILLING_INVOICES_FINALIZED, BILLING_PAYMENTS
from services.billing.payments.base import (
    PAYMENT_STATUS_FAILED,
    PAYMENT_STATUS_PENDING,
    PAYMENT_STATUS_SUCCEEDED,
    PaymentProvider,
    PaymentResult,
)
from services.billing.payments.settlement import SettlementRequest, settle_payment
from services.billing.payments.status import INVOICE_STATUS_FINALIZED, INVOICE_STATUS_PAID
from services.billing.schemas import CloseBillingPeriodSummary, ReconcilePaymentsSummary

logger = get_logger(__name__)
tracer = get_tracer(__name__)

RECONCILE_AFTER_SECONDS = 60
RECONCILE_BATCH_SIZE = 100

# Outcomes of one charge attempt (also used as metric labels)
OUTCOME_SUCCEEDED = "succeeded"
OUTCOME_FAILED = "failed"
OUTCOME_PENDING = "pending"
OUTCOME_PROVIDER_ERROR = "provider_error"
OUTCOME_ALREADY_SETTLED = "already_settled"


def payment_idempotency_key(invoice_id) -> str:
    """One invoice is charged at most once, however often we retry."""
    return f"invoice:{invoice_id}"


@dataclass(frozen=True)
class PaymentToCharge:
    """Everything needed to (re)try one charge."""

    payment_id: str
    tenant_id: str
    invoice_id: str
    amount: Decimal
    currency: str
    idempotency_key: str
    causation_id: str | None   # the payment.initiated event, when we have it


class InvoiceCloser:
    """Finalizes invoices and charges them through the PaymentProvider interface."""

    def __init__(self, database: Database, payment_provider: PaymentProvider, settings: Settings):
        self.database = database
        self.payment_provider = payment_provider
        self.settings = settings

    # ------------------------------------------------------------------
    # Job 1: close billing periods
    # ------------------------------------------------------------------
    async def close_billing_period(self, force_current_period: bool) -> CloseBillingPeriodSummary:
        summary = CloseBillingPeriodSummary()
        with tracer.start_as_current_span("billing.close_billing_period") as span:
            span.set_attribute("billing.force_current_period", force_current_period)

            if force_current_period:
                period_ended_before = None   # every open invoice
            else:
                period_ended_before = datetime.now(timezone.utc)
            invoices = await repository.list_invoices_ready_to_close(self.database, period_ended_before)

            for invoice in invoices:
                payment_to_charge, was_finalized = await self._finalize_invoice(invoice["tenant_id"], invoice["id"])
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
                return None, False   # another run closed it already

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
            new_status = INVOICE_STATUS_PAID   # nothing to charge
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
            extra={"tenant_id": str(tenant_id), "invoice_id": str(invoice_id),
                   "total_amount": str(totals.total_amount), "line_count": totals.line_count},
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

    # ------------------------------------------------------------------
    # Job 2: reconcile pending payments
    # ------------------------------------------------------------------
    async def reconcile_payments(self) -> ReconcilePaymentsSummary:
        summary = ReconcilePaymentsSummary()
        with tracer.start_as_current_span("billing.reconcile_payments"):
            stale_payments = await repository.list_stale_pending_payments(
                self.database, RECONCILE_AFTER_SECONDS, RECONCILE_BATCH_SIZE
            )
            for payment in stale_payments:
                summary.payments_checked = summary.payments_checked + 1
                payment_to_charge = PaymentToCharge(
                    payment_id=str(payment["id"]),
                    tenant_id=str(payment["tenant_id"]),
                    invoice_id=str(payment["invoice_id"]),
                    amount=payment["amount"],
                    currency=payment["currency"],
                    idempotency_key=payment["idempotency_key"],   # SAME key -> never charged twice
                    causation_id=None,
                )
                outcome = await self._charge(payment_to_charge)
                if outcome == OUTCOME_SUCCEEDED:
                    summary.payments_succeeded = summary.payments_succeeded + 1
                elif outcome == OUTCOME_FAILED:
                    summary.payments_failed = summary.payments_failed + 1
                else:
                    summary.payments_still_pending = summary.payments_still_pending + 1

        logger.info("payments reconciled", extra=summary.model_dump())
        return summary

    # ------------------------------------------------------------------
    # One charge: provider call (no transaction) + transaction 2
    # ------------------------------------------------------------------
    async def _charge(self, payment: PaymentToCharge) -> str:
        with tracer.start_as_current_span("billing.charge_payment") as span:
            span.set_attribute("tenant.id", payment.tenant_id)
            span.set_attribute("payment.id", payment.payment_id)

            await repository.record_payment_attempt(self.database, payment.tenant_id, payment.payment_id)
            account_id = await repository.get_payment_account_id(self.database, payment.tenant_id)

            if account_id is None:
                result = PaymentResult(PAYMENT_STATUS_FAILED, None, "no_payment_account")
            else:
                try:
                    result = await self.payment_provider.charge(
                        idempotency_key=payment.idempotency_key,
                        account_id=account_id,
                        amount=payment.amount,
                        currency=payment.currency,
                        description=f"Invoice {payment.invoice_id}",
                    )
                except Exception as error:  # noqa: BLE001 - any provider problem = try again later
                    span.record_exception(error)
                    BILLING_PAYMENTS.labels(OUTCOME_PROVIDER_ERROR).inc()
                    logger.exception("payment provider call failed, payment stays pending",
                                     extra={"payment_id": payment.payment_id, "tenant_id": payment.tenant_id})
                    return OUTCOME_PROVIDER_ERROR

            span.set_attribute("payment.status", result.status)

            if result.status == PAYMENT_STATUS_PENDING:
                # The provider will tell us later (webhook) - just remember its id.
                await repository.set_provider_payment_id(
                    self.database, payment.tenant_id, payment.payment_id, result.provider_payment_id
                )
                BILLING_PAYMENTS.labels(OUTCOME_PENDING).inc()
                return OUTCOME_PENDING

            async with self.database.transaction() as connection:
                saved_event = await settle_payment(
                    connection,
                    SettlementRequest(
                        tenant_id=payment.tenant_id,
                        payment_id=payment.payment_id,
                        new_status=result.status,
                        provider_payment_id=result.provider_payment_id,
                        error=result.error,
                        source_service=self.settings.service_name,
                        causation_id=payment.causation_id,
                    ),
                )

        if saved_event is None:
            BILLING_PAYMENTS.labels(OUTCOME_ALREADY_SETTLED).inc()
            return OUTCOME_ALREADY_SETTLED

        if result.status == PAYMENT_STATUS_SUCCEEDED:
            outcome = OUTCOME_SUCCEEDED
        else:
            outcome = OUTCOME_FAILED
        BILLING_PAYMENTS.labels(outcome).inc()
        return outcome
