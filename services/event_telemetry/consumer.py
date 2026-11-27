"""
EventTelemetryConsumer - counts every domain event in Prometheus.

Diagram: "Observability - Logs / traces / alerts", arrow "Event telemetry".
"OPERATIONS: All modules emit telemetry; observability consumes event metrics as well."

Why a separate consumer and not the audit writer?
    - The AUDIT LOG is the business ledger: every event, stored forever-ish
      (until the tenant's retention), in Postgres.
    - TELEMETRY is operational: cheap counters that Prometheus scrapes, that
      Grafana draws and that alert rules watch. It may be lost on restart.
Mixing the two would make the ledger depend on the monitoring stack.

This consumer is TERMINAL: it writes nothing to the database itself and never
emits events. The only row written is the `processed_events` row the base
class adds (that is what makes "count each event once" work).

Note: counters are bumped inside the consumer transaction. If the commit fails
the event is retried and may be counted twice. That is fine for monitoring
(rates and alerts), which is why billing never uses these numbers.
"""

import time
from datetime import datetime, timezone
from uuid import UUID

import asyncpg

from shared.events import BaseEventConsumer, DomainEvent, EventType
from shared.telemetry.logging_setup import get_logger

from services.event_telemetry import metrics

logger = get_logger(__name__)

OTHER_LABEL = "other"

# Known label values (see docs/CONTRACTS.md). Anything else becomes "other".
KNOWN_TOOL_NAMES = {
    "search_knowledge_base",
    "get_customer_profile",
    "get_call_history",
    "create_support_ticket",
    "schedule_callback",
    "transfer_to_human",
    "lookup_order",
    "get_product_info",
    "lookup_commerce_customer",
}
KNOWN_DEFERRED_REASONS = {"outside_calling_hours", "daily_quota_reached", "concurrency_limit"}
KNOWN_BLOCKED_REASONS = {"do_not_call", "no_consent", "tenant_suspended"}
KNOWN_CALL_OUTCOMES = {"completed", "failed", "transferred"}
KNOWN_SEVERITIES = {"warning", "critical"}
KNOWN_CHANNELS = {"email", "sms"}


def bounded_label(value: object, allowed_values: set[str]) -> str:
    """Return the value if it is in the allowed list, otherwise "other" (keeps cardinality small)."""
    if isinstance(value, str) and value in allowed_values:
        return value
    return OTHER_LABEL


def tenant_label(tenant_id: str | None) -> str:
    """Only real UUIDs become a label value; a broken tenant id becomes "unknown"."""
    if not tenant_id:
        return "unknown"
    try:
        return str(UUID(str(tenant_id)))
    except ValueError:
        return "unknown"


def source_service_label(source_service: str | None) -> str:
    """Service names are short words like "api"; anything weird is folded into "other"."""
    if not source_service or len(source_service) > 40:
        return OTHER_LABEL
    return source_service


def event_type_label(event_type: str) -> str:
    """Event names are a fixed list; a very long or empty name is a bug, fold it into "other"."""
    if not event_type or len(event_type) > 60:
        return OTHER_LABEL
    return event_type


class EventTelemetryConsumer(BaseEventConsumer):
    """Terminal consumer: event stream -> Prometheus counters. Emits no events, writes no business rows."""

    consumer_name = "event-telemetry"
    interested_event_types: set[str] = set()   # empty set = ALL events

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        # `connection` is not used on purpose: telemetry never writes business data.
        record_event_metrics(event)


def record_event_metrics(event: DomainEvent) -> None:
    """Update every metric for one event. A plain function so tests can call it directly."""
    event_type = event_type_label(event.event_type)
    tenant = tenant_label(event.tenant_id)
    payload = event.payload or {}

    metrics.DOMAIN_EVENTS_OBSERVED.labels(event_type, source_service_label(event.source_service)).inc()
    metrics.DOMAIN_EVENTS_BY_TENANT.labels(tenant).inc()

    occurred_at = event.occurred_at
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=timezone.utc)
    age_seconds = (datetime.now(timezone.utc) - occurred_at).total_seconds()
    metrics.DOMAIN_EVENT_AGE_SECONDS.labels(event_type).observe(max(age_seconds, 0))
    metrics.DOMAIN_EVENT_LAST_OBSERVED.set(time.time())

    # Derived business signals (used by alert rules and the Grafana dashboard)
    if event.event_type == EventType.CALL_FAILED:
        metrics.CALLS_FAILED_OBSERVED.labels(tenant).inc()

    elif event.event_type == EventType.CALL_FINALIZED:
        outcome = bounded_label(payload.get("outcome"), KNOWN_CALL_OUTCOMES)
        metrics.CALLS_FINALIZED_OBSERVED.labels(tenant, outcome).inc()

    elif event.event_type == EventType.TOOL_FAILED:
        tool_name = bounded_label(payload.get("tool_name"), KNOWN_TOOL_NAMES)
        metrics.TOOLS_FAILED_OBSERVED.labels(tool_name).inc()

    elif event.event_type == EventType.PAYMENT_FAILED:
        metrics.PAYMENTS_FAILED_OBSERVED.labels(tenant).inc()

    elif event.event_type == EventType.PAYMENT_SUCCEEDED:
        metrics.PAYMENTS_SUCCEEDED_OBSERVED.labels(tenant).inc()

    elif event.event_type == EventType.INVOICE_FINALIZED:
        metrics.INVOICES_FINALIZED_OBSERVED.labels(tenant).inc()

    elif event.event_type == EventType.ALERT_RAISED:
        severity = bounded_label(payload.get("severity"), KNOWN_SEVERITIES)
        metrics.ALERTS_RAISED_OBSERVED.labels(severity).inc()

    elif event.event_type == EventType.CALL_JOB_DEFERRED:
        reason = bounded_label(payload.get("reason"), KNOWN_DEFERRED_REASONS)
        metrics.CALL_JOBS_DEFERRED_OBSERVED.labels(reason).inc()

    elif event.event_type == EventType.CALL_JOB_BLOCKED:
        reason = bounded_label(payload.get("reason"), KNOWN_BLOCKED_REASONS)
        metrics.CALL_JOBS_BLOCKED_OBSERVED.labels(reason).inc()

    elif event.event_type == EventType.NOTIFICATION_FAILED:
        channel = bounded_label(payload.get("channel"), KNOWN_CHANNELS)
        metrics.NOTIFICATIONS_FAILED_OBSERVED.labels(channel).inc()

    logger.debug("event observed", extra={"event_id": event.event_id, "event_type": event_type, "tenant_id": tenant})
