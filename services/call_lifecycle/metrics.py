"""Prometheus metrics for the call lifecycle worker (shown on the worker's /metrics port)."""

from prometheus_client import Counter

CALL_LIFECYCLE_CALLS_FINALIZED = Counter(
    "call_lifecycle_calls_finalized_total",
    "Calls finalized by the call lifecycle worker, by outcome (completed / failed / transferred)",
    ["outcome"],
)

CALL_LIFECYCLE_ARTIFACTS = Counter(
    "call_lifecycle_artifacts_total",
    "Call artifacts written to Cloud Storage, by kind and result (stored / already_stored / storage_error)",
    ["kind", "result"],
)

CALL_LIFECYCLE_TRANSFERS = Counter(
    "call_lifecycle_transfers_total",
    "Transfer events seen by the call lifecycle worker, by stage (requested / forwarded / failed)",
    ["stage"],
)

CALL_LIFECYCLE_RECORDING_DOWNLOADS = Counter(
    "call_lifecycle_recording_downloads_total",
    "Call recording downloads from the voice provider, by result "
    "(downloaded / url_not_allowed / bad_status / not_audio / too_large / empty / network_error)",
    ["result"],
)
