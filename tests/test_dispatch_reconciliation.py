"""Prove reconciliation outbox payloads, atomic writes and metrics; no Docker needed."""

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from prometheus_client import REGISTRY
from shared.config import Settings
from services.call_dispatcher.job_events import DispatchEvents
from services.call_dispatcher.reconciliation import DispatchReconciler


class FakeDatabase:
    def __init__(self):
        self.events = []
        self.active = False
        self.transactions = 0

    @asynccontextmanager
    async def transaction(self):
        self.transactions += 1
        self.active = True
        yield self
        self.active = False

    async def execute(self, sql, *args):
        assert self.active
        self.events.append(args[3])


class FakeRepository:
    def __init__(self, database, failed=(), missing=(), grace=10):
        self.database, self.failed, self.missing, self.grace = database, failed, missing, grace

    async def fail_calls_missing_webhooks(self, connection, **kwargs):
        assert connection is self.database and connection.active
        return self.failed

    async def mark_reports_missing(self, connection, grace_minutes, limit):
        assert connection is self.database and connection.active
        return self.missing if grace_minutes == self.grace else []


def missing_call(**overrides):
    row = dict(
        id=uuid4(),
        tenant_id=uuid4(),
        call_job_id=uuid4(),
        started_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        ended_at=datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc),
        ended_reason="customer-ended-call",
    )
    return row | overrides


def reconciler(database, repository, **settings):
    config = Settings(_env_file=None, **settings)
    return DispatchReconciler(config, database, repository, None, DispatchEvents(config), None)


def test_tp13_failed_and_missing_events_share_one_transaction():
    database = FakeDatabase()
    missing = missing_call()
    failed = missing_call(provider_call_id="provider")
    worker = reconciler(database, FakeRepository(database, [failed], [missing]))
    assert asyncio.run(worker.reconcile_calls()) == 2
    assert database.transactions == 1
    assert [event["event_type"] for event in database.events] == ["call.failed", "call.report.missing"]
    event = database.events[1]
    assert event["tenant_id"] == str(missing["tenant_id"])
    assert event["call_id"] == event["correlation_id"] == str(missing["id"])
    assert event["payload"] == dict(
        reason="report_timeout",
        started_at=missing["started_at"].isoformat(),
        ended_at=missing["ended_at"].isoformat(),
        ended_reason="customer-ended-call",
        call_job_id=str(missing["call_job_id"]),
    )


def test_tp14_missing_event_allows_absent_start_and_job():
    database = FakeDatabase()
    row = missing_call(started_at=None, ended_at=None, call_job_id=None)
    assert asyncio.run(reconciler(database, FakeRepository(database, missing=[row])).reconcile_calls()) == 1
    assert database.events[0]["payload"]["started_at"] is None
    assert database.events[0]["payload"]["ended_at"] is None
    assert database.events[0]["payload"]["call_job_id"] is None


def test_tp15_configured_report_grace_controls_selection(monkeypatch):
    monkeypatch.delenv("REPORT_GRACE_MINUTES", raising=False)
    assert Settings(_env_file=None).report_grace_minutes == 10
    database = FakeDatabase()
    worker = reconciler(
        database, FakeRepository(database, missing=[missing_call()], grace=3), report_grace_minutes=3
    )
    assert asyncio.run(worker.reconcile_calls()) == 1
    assert database.events[0]["event_type"] == "call.report.missing"


def test_tp34_missing_report_repair_is_counted():
    labels = {"job": "reconcile_calls", "action": "report_missing"}
    before = REGISTRY.get_sample_value("call_dispatcher_repairs_total", labels) or 0
    database = FakeDatabase()
    asyncio.run(reconciler(database, FakeRepository(database, missing=[missing_call()])).reconcile_calls())
    assert REGISTRY.get_sample_value("call_dispatcher_repairs_total", labels) == before + 1
