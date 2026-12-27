"""Prometheus metrics for the inbound e-mail webhook."""

from prometheus_client import Counter

# outcome: new | duplicate | unknown_mailbox | bad_signature | invalid
EMAIL_WEBHOOKS_RECEIVED = Counter(
    "api_email_webhooks_received_total",
    "Inbound e-mail webhooks received by the API",
    ["outcome"],
)
