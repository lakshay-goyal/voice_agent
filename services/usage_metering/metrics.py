"""Prometheus metrics of the usage metering worker (scraped on METRICS_PORT 9104)."""

from prometheus_client import Counter

USAGE_METERING_RECORDS = Counter(
    "usage_metering_records_total",
    "Usage events seen by usage metering, by what happened to them",
    ["usage_type", "outcome"],   # outcome: recorded | duplicate | skipped | not_billable
)

USAGE_METERING_RATED_AMOUNT = Counter(
    "usage_metering_rated_amount_total",
    "Money rated by usage metering (sum of usage_records.total_cost)",
    ["usage_type", "currency"],
)
