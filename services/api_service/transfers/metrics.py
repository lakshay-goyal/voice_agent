"""Prometheus metrics for human transfers."""

from prometheus_client import Counter

CALL_TRANSFERS_TOTAL = Counter(
    "api_call_transfers_total",
    "Human transfers by outcome",
    ["outcome"],  # requested | forwarded | failed | no_destination
)
