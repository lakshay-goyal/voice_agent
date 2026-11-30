"""Charge pending payments outside invoice transactions and retry uncertain results.

Provider calls never hold an invoice lock. Final results are saved with their
invoice status and outbox event in a separate settlement transaction.
"""

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from shared.config import Settings
from shared.database.connection import Database
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.billing import repository
from services.billing.metrics import BILLING_PAYMENTS
from services.billing.payments.base import (
    PAYMENT_STATUS_FAILED,
    PAYMENT_STATUS_PENDING,
    PAYMENT_STATUS_SUCCEEDED,
    PaymentProvider,
    PaymentResult,
)
from services.billing.payments.settlement import SettlementRequest, settle_payment
from services.billing.schemas import ReconcilePaymentsSummary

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


def payment_idempotency_key(invoice_id: str | UUID) -> str:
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
    causation_id: str | None  # the payment.initiated event, when we have it


class PaymentCharger:
    """Call the payment provider and reconcile pending payments with the same key."""

    def __init__(self, database: Database, payment_provider: PaymentProvider, settings: Settings) -> None:
        self.database = database
        self.payment_provider = payment_provider
        self.settings = settings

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
                    idempotency_key=payment["idempotency_key"],  # SAME key -> never charged twice
                    causation_id=None,
                )
                outcome = await self.charge(payment_to_charge)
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
    async def charge(self, payment: PaymentToCharge) -> str:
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
                    logger.exception(
                        "payment provider call failed, payment stays pending",
                        extra={"payment_id": payment.payment_id, "tenant_id": payment.tenant_id},
                    )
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
