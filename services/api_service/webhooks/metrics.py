"""Prometheus metrics for incoming provider webhooks."""

from prometheus_client import Counter, Histogram

WEBHOOKS_RECEIVED = Counter(
    "vapi_webhooks_received_total",
    "Webhooks received from the voice provider",
    ["message_type", "outcome"],  # outcome: new | duplicate | unknown_tenant
)

WEBHOOK_SECONDS = Histogram(
    "vapi_webhook_seconds",
    "Time to handle one Vapi webhook, by envelope (tool_envelope / live_lookup / call_envelope)",
    ["envelope"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

TENANT_RESOLUTIONS = Counter(
    "vapi_webhook_tenant_resolutions_total",
    "How the tenant of a webhook was found",
    ["source"],  # provider_call_id | metadata_call_id | phone_number | phone_number_id | unknown
)
