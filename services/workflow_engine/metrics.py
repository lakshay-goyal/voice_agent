"""
Prometheus metrics for the workflow engine (served on its METRICS_PORT, 9109).

Names start with `workflow_engine_` so they never clash with other services.
"""

from prometheus_client import Counter

WORKFLOW_EVENTS_HANDLED = Counter(
    "workflow_engine_events_handled_total",
    "Business events the workflow engine handled, by event type and outcome",
    [
        "event_type",
        "outcome",
    ],  # outcome examples: call_job_scheduled | notification_requested | skipped_unknown_customer
)

WORKFLOW_CALL_JOBS_SCHEDULED = Counter(
    "workflow_engine_call_jobs_scheduled_total",
    "Call jobs created through the application scheduling interface, by workflow",
    ["workflow"],  # commerce | campaign | redial
)

WORKFLOW_NOTIFICATIONS_REQUESTED = Counter(
    "workflow_engine_notifications_requested_total",
    "notification.requested events emitted by workflows, by channel",
    ["channel"],
)

WORKFLOW_CAMPAIGN_CUSTOMERS_SKIPPED = Counter(
    "workflow_engine_campaign_customers_skipped_total",
    "Campaign customers that got no call job, by reason",
    ["reason"],  # do_not_call | unknown_customer
)
