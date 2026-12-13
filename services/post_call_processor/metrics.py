"""Prometheus metrics of the post-call processor (scraped on METRICS_PORT 9112)."""

from prometheus_client import Counter

POST_CALL_PROCESSED = Counter(
    "post_call_processed_total",
    "Finished calls post-processed, by final resolution status "
    "(resolved / unresolved / transferred / callback_scheduled / failed)",
    ["resolution_status"],
)

POST_CALL_ARTIFACTS = Counter(
    "post_call_artifacts_total",
    "Call artifacts written to Cloud Storage, by kind and result (stored / already_stored / storage_error)",
    ["kind", "result"],
)

POST_CALL_RECORDING_DOWNLOADS = Counter(
    "post_call_recording_downloads_total",
    "Call recording downloads from the voice provider, by result "
    "(downloaded / url_not_allowed / bad_status / not_audio / too_large / empty / network_error)",
    ["result"],
)

POST_CALL_CRM_UPDATES = Counter(
    "post_call_crm_updates_total",
    "CRM updates after a call, by result (updated / not_updated / skipped_no_customer / skipped_no_store / already_synced)",
    ["result"],
)

POST_CALL_CALLBACKS = Counter(
    "post_call_callbacks_total",
    "Callback decisions after a call, by result (scheduled / skipped_* reason)",
    ["result"],
)

POST_CALL_NOTIFICATIONS = Counter(
    "post_call_notifications_requested_total",
    "notification.requested events emitted by the post-call processor, by template",
    ["template"],
)

POST_CALL_LATE_REPORTS = Counter(
    "post_call_late_reports_total",
    "call.report.enriched handled by post-call, by result "
    "(artifacts_requested / summary_registered / both / nothing_to_do)",
    ["result"],
)
