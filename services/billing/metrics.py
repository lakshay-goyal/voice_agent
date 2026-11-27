"""Prometheus metrics of the billing worker (scraped on METRICS_PORT 9110)."""

from prometheus_client import Counter

BILLING_LINE_ITEMS = Counter(
    "billing_line_items_total",
    "usage.recorded events turned into invoice lines",
    ["outcome"],   # added | duplicate
)

BILLING_INVOICES_FINALIZED = Counter(
    "billing_invoices_finalized_total",
    "Invoices finalized by the close-billing-period job",
    ["needs_payment"],   # "true" | "false" (zero-amount invoices are paid without a charge)
)

BILLING_PAYMENTS = Counter(
    "billing_payments_total",
    "Payment attempts made by billing, by outcome",
    ["outcome"],   # succeeded | failed | pending | provider_error | already_settled
)

BILLING_INVOICED_AMOUNT = Counter(
    "billing_invoiced_amount_total",
    "Sum of finalized invoice totals",
    ["currency"],
)

STRIPE_API_REQUESTS = Counter(
    "billing_stripe_requests_total",
    "Calls to the Stripe PaymentIntents API, by outcome",
    ["outcome"],   # succeeded | pending | failed | unavailable
)
