"""
Payment status rules - which status changes are allowed.

Payments can be settled from two places: the billing worker (after it called
the provider) and the payment webhook in the API. Both use these rules, so a
late or repeated message can never move a payment "backwards" (for example a
late "failed" webhook must not undo a payment that already succeeded).

    pending   -> succeeded | failed
    failed    -> succeeded           (the provider reports a later success)
    succeeded -> (final)
"""

from services.billing.payments.base import (
    PAYMENT_STATUS_FAILED,
    PAYMENT_STATUS_PENDING,
    PAYMENT_STATUS_SUCCEEDED,
)

INVOICE_STATUS_OPEN = "open"
INVOICE_STATUS_FINALIZED = "finalized"
INVOICE_STATUS_PAID = "paid"
INVOICE_STATUS_PAYMENT_FAILED = "payment_failed"

ALLOWED_PAYMENT_TRANSITIONS = {
    PAYMENT_STATUS_PENDING: {PAYMENT_STATUS_SUCCEEDED, PAYMENT_STATUS_FAILED},
    PAYMENT_STATUS_FAILED: {PAYMENT_STATUS_SUCCEEDED},
    PAYMENT_STATUS_SUCCEEDED: set(),
}


def payment_transition_allowed(current_status: str, new_status: str) -> bool:
    allowed_next_statuses = ALLOWED_PAYMENT_TRANSITIONS.get(current_status, set())
    return new_status in allowed_next_statuses


def invoice_status_for_payment(payment_status: str) -> str:
    """The invoice follows its payment: succeeded -> paid, failed -> payment_failed."""
    if payment_status == PAYMENT_STATUS_SUCCEEDED:
        return INVOICE_STATUS_PAID
    if payment_status == PAYMENT_STATUS_FAILED:
        return INVOICE_STATUS_PAYMENT_FAILED
    raise ValueError(f"payment status {payment_status!r} does not settle an invoice")
