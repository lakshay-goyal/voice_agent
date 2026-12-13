"""Pure-logic tests for the scheduler: cron table, due-ness, alert + retention helpers."""

from datetime import datetime, timedelta, timezone

from shared.config import Settings
from shared.tenancy import DEFAULT_TENANT_ID, SECOND_TENANT_ID
from services.scheduler.jobs.dead_letter_alerts import choose_alert_tenant, should_raise_dead_letter_alert
from services.scheduler.jobs.http_job import HttpTriggerJob
from services.scheduler.jobs.registry import build_job_registry
from services.scheduler.jobs.requeue_overdue_jobs import build_call_job_scheduled_payload
from services.scheduler.jobs.retention_cleanup import parse_deleted_count
from services.scheduler.jobs.sweep_stuck_tools import STUCK_TOOL_ERROR, build_stuck_tool_failed_payload
from services.scheduler.timing_rules import advisory_lock_key, is_job_due

# The "Scheduler jobs" table of docs/CONTRACTS.md
EXPECTED_INTERVALS = {
    "recover_stuck_jobs": 60,
    "reconcile_dials": 60,
    "reconcile_calls": 60,
    "sweep_stuck_tools": 60,
    "requeue_overdue_jobs": 120,
    "dead_letter_alerts": 60,
    "retention_cleanup": 3600,
    "close_billing_period": 3600,
    "reconcile_payments": 300,
    # docs/CONTRACTS.md "Batch 2" - stream trimming + consumer lag gauges
    "trim_event_stream": 60,
    "event_stream_health": 15,
    "sweep_stuck_notifications": 60,
}
EVENT_BUS_JOBS = {"trim_event_stream", "event_stream_health"}


def _settings() -> Settings:
    return Settings(call_dispatcher_url="http://call-dispatcher:8080/", billing_url="http://billing:8080")


def test_registry_matches_contract():
    registry = build_job_registry(_settings())
    assert list(registry) == list(EXPECTED_INTERVALS)
    for name, job in registry.items():
        assert job.name == name
        assert job.interval_seconds == EXPECTED_INTERVALS[name]


def test_http_jobs_point_at_owning_services():
    registry = build_job_registry(_settings())
    expected_urls = {
        "recover_stuck_jobs": "http://call-dispatcher:8080/jobs/recover-stuck-jobs",
        "reconcile_dials": "http://call-dispatcher:8080/jobs/reconcile-dials",
        "reconcile_calls": "http://call-dispatcher:8080/jobs/reconcile-calls",
        "close_billing_period": "http://billing:8080/jobs/close-billing-period",
        "reconcile_payments": "http://billing:8080/jobs/reconcile-payments",
        "sweep_stuck_notifications": "http://notification:8080/jobs/sweep-stuck-notifications",
    }
    http_jobs = {name: job for name, job in registry.items() if isinstance(job, HttpTriggerJob)}
    assert {name: job.url for name, job in http_jobs.items()} == expected_urls
    assert registry["close_billing_period"].body == {"force_current_period": False}
    for name, job in registry.items():
        if name in expected_urls:
            assert job.kind == "http"
        elif name in EVENT_BUS_JOBS:
            assert job.kind == "event_bus"
        else:
            assert job.kind == "local_sql"


def test_is_job_due():
    now = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    assert is_job_due(None, 60, now)
    assert not is_job_due(now - timedelta(seconds=59), 60, now)
    assert is_job_due(now - timedelta(seconds=60), 60, now)
    assert is_job_due(now - timedelta(hours=2), 3600, now)


def test_advisory_lock_key_is_namespaced():
    assert advisory_lock_key("retention_cleanup") == "scheduler:retention_cleanup"


def test_dead_letter_alert_rules():
    # below threshold / nothing there
    assert not should_raise_dead_letter_alert(0, 1, None, None)
    assert not should_raise_dead_letter_alert(2, 5, 10, None)
    # first time over the threshold
    assert should_raise_dead_letter_alert(1, 1, 7, None)
    # nothing new since last alert -> stay quiet
    assert not should_raise_dead_letter_alert(3, 1, 7, 7)
    # new dead letters arrived -> alert again
    assert should_raise_dead_letter_alert(4, 1, 8, 7)


def test_choose_alert_tenant():
    assert choose_alert_tenant([SECOND_TENANT_ID, SECOND_TENANT_ID]) == SECOND_TENANT_ID
    assert choose_alert_tenant([SECOND_TENANT_ID, DEFAULT_TENANT_ID]) == DEFAULT_TENANT_ID
    assert choose_alert_tenant([None]) == DEFAULT_TENANT_ID
    assert choose_alert_tenant([]) == DEFAULT_TENANT_ID


def test_stuck_tool_payload():
    started = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    payload = build_stuck_tool_failed_payload("lookup_order", started, started + timedelta(seconds=150))
    assert payload == {"tool_name": "lookup_order", "error": STUCK_TOOL_ERROR, "duration_ms": 150_000}
    assert STUCK_TOOL_ERROR == "timed_out_stuck_in_requested"


def test_requeue_payload_matches_scheduling_interface_shape():
    scheduled_at = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    row = {
        "id": "job-1",
        "customer_id": "cust-1",
        "scheduled_at": scheduled_at,
        "reason": "r",
        "campaign_id": None,
    }
    payload = build_call_job_scheduled_payload(row)
    assert payload == {
        "call_job_id": "job-1",
        "customer_id": "cust-1",
        "scheduled_at": scheduled_at.isoformat(),
        "reason": "r",
        "campaign_id": None,
    }


def test_parse_deleted_count():
    assert parse_deleted_count("DELETE 42") == 42
    assert parse_deleted_count("DELETE 0") == 0
    assert parse_deleted_count("") == 0


def test_event_stream_health_lag_gauge_value():
    from shared.events.event_bus import GroupHealth
    from services.scheduler.jobs.event_stream_health import UNKNOWN_LAG, lag_gauge_value

    assert lag_gauge_value(GroupHealth(group="audit-writer", lag=12, pending=0)) == 12
    assert lag_gauge_value(GroupHealth(group="audit-writer", lag=None, pending=3)) == UNKNOWN_LAG


def test_tp36_notification_sweep_is_last_http_job(monkeypatch):
    monkeypatch.delenv("NOTIFICATION_SERVICE_URL", raising=False)
    assert Settings(_env_file=None).notification_service_url == "http://notification:8080"
    registry = build_job_registry(
        Settings(_env_file=None, notification_service_url="http://notification:8080/")
    )
    assert list(registry)[-1] == "sweep_stuck_notifications"
    job = registry["sweep_stuck_notifications"]
    assert job.kind == "http" and job.interval_seconds == 60
    assert job.url == "http://notification:8080/jobs/sweep-stuck-notifications"
