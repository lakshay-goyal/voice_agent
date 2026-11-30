"""
Prometheus metrics produced by the event telemetry worker.

Why do these exist next to the per-service metrics?
Each service counts its own technical work (HTTP calls, retries, ...). These
metrics count the BUSINESS story told by the event stream ("how many calls
failed?", "how many payments failed?"). Alert rules in
infra/prometheus/alert_rules.yml use them as business signals.

CARDINALITY RULE: every label value comes from a small, known list. Unknown
values are reported as "other" so a buggy producer can never create millions
of time series. Tenants are few (a handful of companies), so a tenant label is ok.
"""

from prometheus_client import Counter, Gauge, Histogram

DOMAIN_EVENTS_OBSERVED = Counter(
    "domain_events_observed_total",
    "Every domain event seen on the event bus",
    ["event_type", "source_service"],
)

DOMAIN_EVENTS_BY_TENANT = Counter(
    "domain_events_by_tenant_total",
    "Domain events per tenant (tenants are few, so this label stays small)",
    ["tenant_id"],
)

DOMAIN_EVENT_AGE_SECONDS = Histogram(
    "domain_event_age_at_observation_seconds",
    "How old an event was when telemetry saw it (outbox + bus delay)",
    ["event_type"],
    buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 300, 900),
)

DOMAIN_EVENT_LAST_OBSERVED = Gauge(
    "domain_event_last_observed_timestamp_seconds",
    "Unix time of the last event telemetry saw (flat line = event flow stopped)",
)

# ---------------------------------------------------------------------------
# Derived business counters (one per signal an alert rule needs)
# ---------------------------------------------------------------------------

CALLS_FAILED_OBSERVED = Counter(
    "calls_failed_observed_total",
    "call.failed events (dial failed / missed webhooks)",
    ["tenant_id"],
)

CALLS_FINALIZED_OBSERVED = Counter(
    "calls_finalized_observed_total",
    "call.finalized events by outcome (completed / failed / transferred)",
    ["tenant_id", "outcome"],
)

CALL_REPORTS_RECEIVED_OBSERVED = Counter(
    "call_reports_received_observed_total",
    "call.report.received events (end-of-call reports; a call is finalized only after one)",
    ["tenant_id"],
)

CALLS_POST_PROCESSED_OBSERVED = Counter(
    "calls_post_processed_observed_total",
    "call.post_processed events by resolution status",
    ["tenant_id", "resolution_status"],
)

BILLING_USAGE_ACCRUED_OBSERVED = Counter(
    "billing_usage_accrued_observed_total",
    "billing.usage.accrued events (usage added to an open invoice) by usage type",
    ["tenant_id", "usage_type"],
)

TOOLS_FAILED_OBSERVED = Counter(
    "tools_failed_observed_total",
    "tool.failed events by tool name",
    ["tool_name"],
)

PAYMENTS_FAILED_OBSERVED = Counter(
    "payments_failed_observed_total",
    "payment.failed events",
    ["tenant_id"],
)

PAYMENTS_SUCCEEDED_OBSERVED = Counter(
    "payments_succeeded_observed_total",
    "payment.succeeded events",
    ["tenant_id"],
)

INVOICES_FINALIZED_OBSERVED = Counter(
    "invoices_finalized_observed_total",
    "invoice.finalized events",
    ["tenant_id"],
)

ALERTS_RAISED_OBSERVED = Counter(
    "alerts_raised_observed_total",
    "alert.raised events by severity",
    ["severity"],
)

CALL_JOBS_DEFERRED_OBSERVED = Counter(
    "call_jobs_deferred_observed_total",
    "call_job.deferred events by reason (calling hours, quota, concurrency)",
    ["reason"],
)

CALL_JOBS_BLOCKED_OBSERVED = Counter(
    "call_jobs_blocked_observed_total",
    "call_job.blocked events by reason (do-not-call, consent, suspended tenant)",
    ["reason"],
)

NOTIFICATIONS_FAILED_OBSERVED = Counter(
    "notifications_failed_observed_total",
    "notification.failed events by channel",
    ["channel"],
)
