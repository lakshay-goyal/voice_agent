"""Unit tests for the event telemetry consumer (no Docker: a dummy connection is enough)."""

import asyncio

from prometheus_client import REGISTRY

from services.event_telemetry.consumer import (
    EXTRA_COUNTERS,
    EventTelemetryConsumer,
    bounded_label,
    record_event_metrics,
    tenant_label,
)
from shared.events import DomainEvent, EventType
from shared.tenancy import DEFAULT_TENANT_ID
from shared.voice.tool_catalog import ALL_TOOL_NAMES


class ConnectionThatMustNotBeUsed:
    """Telemetry is terminal and writes nothing: any DB call fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"event telemetry must not use the connection (called {name})")


def metric_value(name: str, labels: dict) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def build_consumer() -> EventTelemetryConsumer:
    return EventTelemetryConsumer(database=None, event_bus=None, settings=None)


def test_every_event_is_counted_by_type_source_and_tenant():
    event = DomainEvent(event_type=EventType.CALL_STARTED, source_service="api", tenant_id=DEFAULT_TENANT_ID)
    type_labels = {"event_type": "call.started", "source_service": "api"}
    tenant_labels = {"tenant_id": DEFAULT_TENANT_ID}
    before_type = metric_value("domain_events_observed_total", type_labels)
    before_tenant = metric_value("domain_events_by_tenant_total", tenant_labels)
    before_age_count = metric_value(
        "domain_event_age_at_observation_seconds_count", {"event_type": "call.started"}
    )

    asyncio.run(build_consumer().handle_event(event, ConnectionThatMustNotBeUsed()))

    assert metric_value("domain_events_observed_total", type_labels) == before_type + 1
    assert metric_value("domain_events_by_tenant_total", tenant_labels) == before_tenant + 1
    assert (
        metric_value("domain_event_age_at_observation_seconds_count", {"event_type": "call.started"})
        == before_age_count + 1
    )


def test_call_failed_and_finalized_feed_the_call_failure_counters():
    tenant_labels = {"tenant_id": DEFAULT_TENANT_ID}
    before_failed = metric_value("calls_failed_observed_total", tenant_labels)
    finalized_labels = {"tenant_id": DEFAULT_TENANT_ID, "outcome": "failed"}
    before_finalized = metric_value("calls_finalized_observed_total", finalized_labels)

    record_event_metrics(
        DomainEvent(
            event_type=EventType.CALL_FAILED, tenant_id=DEFAULT_TENANT_ID, payload={"reason": "no_answer"}
        )
    )
    record_event_metrics(
        DomainEvent(
            event_type=EventType.CALL_FINALIZED, tenant_id=DEFAULT_TENANT_ID, payload={"outcome": "failed"}
        )
    )

    assert metric_value("calls_failed_observed_total", tenant_labels) == before_failed + 1
    assert metric_value("calls_finalized_observed_total", finalized_labels) == before_finalized + 1


def test_tool_payment_alert_and_deferred_counters():
    checks = [
        (
            DomainEvent(
                event_type=EventType.TOOL_FAILED,
                tenant_id=DEFAULT_TENANT_ID,
                payload={"tool_name": "lookup_order", "error": "boom"},
            ),
            "tools_failed_observed_total",
            {"tool_name": "lookup_order"},
        ),
        (
            DomainEvent(event_type=EventType.PAYMENT_FAILED, tenant_id=DEFAULT_TENANT_ID, payload={}),
            "payments_failed_observed_total",
            {"tenant_id": DEFAULT_TENANT_ID},
        ),
        (
            DomainEvent(
                event_type=EventType.ALERT_RAISED,
                tenant_id=DEFAULT_TENANT_ID,
                payload={"severity": "critical"},
            ),
            "alerts_raised_observed_total",
            {"severity": "critical"},
        ),
        (
            DomainEvent(
                event_type=EventType.CALL_JOB_DEFERRED,
                tenant_id=DEFAULT_TENANT_ID,
                payload={"reason": "daily_quota_reached"},
            ),
            "call_jobs_deferred_observed_total",
            {"reason": "daily_quota_reached"},
        ),
    ]
    for event, metric_name, labels in checks:
        before = metric_value(metric_name, labels)
        record_event_metrics(event)
        assert metric_value(metric_name, labels) == before + 1, metric_name


def test_unknown_label_values_are_folded_into_other():
    before = metric_value("tools_failed_observed_total", {"tool_name": "other"})
    record_event_metrics(
        DomainEvent(
            event_type=EventType.TOOL_FAILED,
            tenant_id=DEFAULT_TENANT_ID,
            payload={"tool_name": "made-up-tool-123"},
        )
    )
    assert metric_value("tools_failed_observed_total", {"tool_name": "other"}) == before + 1
    assert bounded_label(None, {"a"}) == "other"
    assert tenant_label("not-a-uuid") == "unknown"
    assert tenant_label(None) == "unknown"


def test_consumer_listens_to_every_event():
    assert EventTelemetryConsumer.interested_event_types == set()
    assert EventTelemetryConsumer.consumer_name == "event-telemetry"


def test_post_call_and_billing_workflow_events_feed_their_counters():
    checks = [
        (
            DomainEvent(event_type=EventType.CALL_REPORT_RECEIVED, tenant_id=DEFAULT_TENANT_ID, payload={}),
            "call_reports_received_observed_total",
            {"tenant_id": DEFAULT_TENANT_ID},
        ),
        (
            DomainEvent(
                event_type=EventType.CALL_POST_PROCESSED,
                tenant_id=DEFAULT_TENANT_ID,
                payload={"resolution_status": "callback_scheduled"},
            ),
            "calls_post_processed_observed_total",
            {"tenant_id": DEFAULT_TENANT_ID, "resolution_status": "callback_scheduled"},
        ),
        (
            DomainEvent(
                event_type=EventType.CALL_POST_PROCESSED,
                tenant_id=DEFAULT_TENANT_ID,
                payload={"resolution_status": "made-up"},
            ),
            "calls_post_processed_observed_total",
            {"tenant_id": DEFAULT_TENANT_ID, "resolution_status": "other"},
        ),
        (
            DomainEvent(
                event_type=EventType.BILLING_USAGE_ACCRUED,
                tenant_id=DEFAULT_TENANT_ID,
                payload={"usage_type": "tool_call", "amount": "0.010000"},
            ),
            "billing_usage_accrued_observed_total",
            {"tenant_id": DEFAULT_TENANT_ID, "usage_type": "tool_call"},
        ),
    ]
    for event, metric_name, labels in checks:
        before = metric_value(metric_name, labels)
        record_event_metrics(event)
        assert metric_value(metric_name, labels) == before + 1, metric_name


def test_every_event_in_the_dispatch_table_bumps_its_counter_without_payload():
    # An empty payload must never crash a counter (labels fall back to "other").
    for event_type in EXTRA_COUNTERS:
        before = metric_value(
            "domain_events_observed_total", {"event_type": event_type, "source_service": "api"}
        )
        record_event_metrics(
            DomainEvent(event_type=event_type, source_service="api", tenant_id=DEFAULT_TENANT_ID)
        )
        after = metric_value(
            "domain_events_observed_total", {"event_type": event_type, "source_service": "api"}
        )
        assert after == before + 1, event_type
    assert len(EXTRA_COUNTERS) == 13


def test_every_tool_of_the_catalog_keeps_its_own_label():
    for tool_name in ALL_TOOL_NAMES:
        before = metric_value("tools_failed_observed_total", {"tool_name": tool_name})
        record_event_metrics(
            DomainEvent(
                event_type=EventType.TOOL_FAILED,
                tenant_id=DEFAULT_TENANT_ID,
                payload={"tool_name": tool_name},
            )
        )
        assert metric_value("tools_failed_observed_total", {"tool_name": tool_name}) == before + 1, tool_name
