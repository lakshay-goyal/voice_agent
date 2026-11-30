"""Prometheus metrics for the call lifecycle worker (shown on the worker's /metrics port)."""

from prometheus_client import Counter, Histogram

CALL_LIFECYCLE_CALLS_FINALIZED = Counter(
    "call_lifecycle_calls_finalized_total",
    "Calls finalized by the call lifecycle worker, by outcome (completed / failed / transferred)",
    ["outcome"],
)

CALL_LIFECYCLE_TRANSFERS = Counter(
    "call_lifecycle_transfers_total",
    "Transfer events seen by the call lifecycle worker, by stage (requested / forwarded / failed)",
    ["stage"],
)


LATE_REPORT_DURATION_DRIFT_SECONDS = Histogram(
    "late_report_duration_drift_seconds",
    "Absolute difference between a late report's duration and the billed duration",
)
