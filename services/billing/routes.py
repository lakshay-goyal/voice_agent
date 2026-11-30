"""
Internal job endpoints of the billing worker (served on port 8080 by run_worker).

The scheduler ("Cloud Scheduler") calls them over HTTP with X-Internal-Token:
    POST /jobs/close-billing-period   body {"force_current_period": bool}
    POST /jobs/reconcile-payments
Routes stay thin: invoice closing and payment reconciliation have separate services.
"""

from fastapi import APIRouter, Depends

from shared.security.internal_auth import require_internal_token

from services.billing.invoicing import InvoiceCloser
from services.billing.payments.payment_charger import PaymentCharger
from services.billing.schemas import (
    CloseBillingPeriodRequest,
    CloseBillingPeriodSummary,
    ReconcilePaymentsSummary,
)


def build_jobs_router(invoice_closer: InvoiceCloser, payment_charger: PaymentCharger) -> APIRouter:
    """Expose job services assembled by the worker composition root."""
    router = APIRouter(prefix="/jobs", tags=["billing-jobs"], dependencies=[Depends(require_internal_token)])

    @router.post("/close-billing-period", response_model=CloseBillingPeriodSummary)
    async def close_billing_period(
        request: CloseBillingPeriodRequest | None = None,
    ) -> CloseBillingPeriodSummary:
        force_current_period = False
        if request is not None:
            force_current_period = request.force_current_period
        return await invoice_closer.close_billing_period(force_current_period)

    @router.post("/reconcile-payments", response_model=ReconcilePaymentsSummary)
    async def reconcile_payments() -> ReconcilePaymentsSummary:
        return await payment_charger.reconcile_payments()

    return router
