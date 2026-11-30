"""Prometheus metrics of the payment webhook ingress (exposed on the API's /metrics)."""

from prometheus_client import Counter

API_PAYMENT_WEBHOOKS = Counter(
    "api_payment_webhooks_total",
    "Payment provider webhooks received by the API",
    [
        "outcome"
    ],  # settled | duplicate | ignored | unknown_payment | unknown_account | bad_signature | invalid
)
