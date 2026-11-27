"""Prometheus metrics for commerce webhook ingress."""

from prometheus_client import Counter

# outcome: new | duplicate | ignored (unknown type) | unknown_store | bad_signature | invalid
COMMERCE_WEBHOOKS_RECEIVED = Counter(
    "api_commerce_webhooks_received_total",
    "Commerce webhooks received by the API",
    ["webhook_type", "outcome"],
)
