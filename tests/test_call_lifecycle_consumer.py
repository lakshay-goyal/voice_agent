"""Prove timeout finalization and late enrichment with rollback/savepoints; Postgres needed."""

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from shared.config import get_settings, Settings
from shared.database.connection import _setup_connection

from prometheus_client import REGISTRY
from shared.events import DomainEvent
from services.call_lifecycle.consumer import CallLifecycleConsumer
from services.usage_metering.consumer import UsageMeteringConsumer

ACME = "00000000-0000-0000-0000-000000000001"
GLOBEX = "00000000-0000-0000-0000-000000000002"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def database_test(function):
    """One event loop and one rolled-back connection per scenario, including nested savepoints."""

    def run():
        async def scenario():
            try:
                connection = await asyncpg.connect(get_settings().database_url, timeout=3)
            except (OSError, asyncpg.PostgresError, asyncio.TimeoutError):
                pytest.skip("Postgres unavailable; start the repository Compose stack")
            await _setup_connection(connection)
            transaction = connection.transaction()
            await transaction.start()
            try:
                yield_result = await function(connection)
                return yield_result
            finally:
                await transaction.rollback()
                await connection.close()

        return asyncio.run(scenario())

    run.__name__ = function.__name__
    run.__doc__ = function.__doc__
    return run


async def insert_call(
    connection,
    status="ended",
    age=11,
    tenant=ACME,
    started=START,
    ended=START + timedelta(seconds=95),
    reason="customer-ended-call",
    duration=None,
    summary=None,
    transcript=None,
    recording=None,
    job=False,
):
    job_id = None
    if job:
        customer_id = await connection.fetchval(
            "INSERT INTO customers (tenant_id, full_name, phone_number) VALUES ($1,'Timeout test',$2) RETURNING id",
            tenant,
            "+" + str(uuid4().int)[:14],
        )
        job_id = await connection.fetchval(
            "INSERT INTO call_jobs (tenant_id, customer_id, reason, status) VALUES ($1,$2,'Test','dialed') RETURNING id",
            tenant,
            customer_id,
        )
    return await connection.fetchrow(
        """INSERT INTO calls (tenant_id, direction, status, provider_call_id, started_at, ended_at,
               ended_reason, duration_seconds, summary, transcript, recording_url, call_job_id, updated_at)
           VALUES ($1,'outbound',$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,now()-make_interval(mins=>$12)) RETURNING *""",
        tenant,
        status,
        str(uuid4()),
        started,
        ended,
        reason,
        duration,
        summary,
        transcript,
        recording,
        job_id,
        age,
    )


async def insert_report(connection, call):
    return await connection.fetchval(
        "INSERT INTO call_reports (tenant_id,call_id) VALUES ($1,$2) RETURNING id",
        call["tenant_id"],
        call["id"],
    )


async def stored_call(connection, call):
    return await connection.fetchrow(
        "SELECT * FROM calls WHERE tenant_id=$1 AND id=$2", call["tenant_id"], call["id"]
    )


class SavepointDatabase:
    """Let the real consumer own savepoints without committing fixture rows."""

    def __init__(self, connection):
        self.connection = connection

    @asynccontextmanager
    async def transaction(self):
        async with self.connection.transaction():
            yield self.connection


def consumer(connection):
    return CallLifecycleConsumer(SavepointDatabase(connection), None, Settings(_env_file=None))


def event(call, kind="call.report.missing", tenant=None, **payload):
    return DomainEvent(
        event_type=kind,
        source_service="test",
        tenant_id=tenant or str(call["tenant_id"]),
        call_id=str(call["id"]),
        correlation_id=str(call["id"]),
        payload=payload,
    )


def report_event(call, **overrides):
    payload = dict(
        call_report_id=str(uuid4()),
        duration_seconds=120,
        summary="Order late",
        transcript="User: help",
        recording_url="http://x/r.wav",
        messages=[{"role": "user", "content": "help"}, {"role": "assistant", "content": "on it"}],
    )
    return event(call, "call.report.received", **(payload | overrides))


async def outbox(connection, call, kind=None):
    rows = await connection.fetch(
        "SELECT envelope FROM outbox_events WHERE tenant_id=$1 AND envelope->>'call_id'=$2",
        call["tenant_id"],
        str(call["id"]),
    )
    return [row["envelope"] for row in rows if kind is None or row["envelope"]["event_type"] == kind]


async def finish(connection, call):
    worker = consumer(connection)
    assert "call.report.missing" in worker.interested_event_types
    await worker.handle_event(event(call), connection)
    return await stored_call(connection, call)


@database_test
async def test_tp16_missing_report_finalizes_from_facts_and_completes_job(connection):
    call = await insert_call(connection, job=True)
    stored = await finish(connection, call)
    assert (stored["status"], stored["duration_seconds"]) == ("finalized", 95)
    assert (
        await connection.fetchval(
            "SELECT status FROM call_jobs WHERE tenant_id=$1 AND id=$2",
            call["tenant_id"],
            call["call_job_id"],
        )
        == "completed"
    )
    events = await outbox(connection, call)
    assert len(events) == 1 and events[0]["event_type"] == "call.finalized"
    assert events[0]["payload"]["duration_seconds"] == 95
    assert events[0]["payload"]["outcome"] == "completed"
    assert events[0]["payload"]["ended_reason"] == "customer-ended-call"


@database_test
async def test_tp17_never_connected_call_finalizes_failed_with_zero_duration(connection):
    call = await insert_call(connection, started=None)
    stored = await finish(connection, call)
    assert (stored["status"], stored["duration_seconds"]) == ("failed", 0)
    events = await outbox(connection, call, "call.finalized")
    assert len(events) == 1 and events[0]["payload"]["outcome"] == "failed"
    assert events[0]["payload"]["duration_seconds"] == 0


@database_test
async def test_tp18_saved_report_wins_over_timeout_event(connection):
    call = await insert_call(connection)
    report_id = await insert_report(connection, call)
    assert (await finish(connection, call))["status"] == "ended"
    assert await outbox(connection, call) == []
    await consumer(connection).handle_event(report_event(call, call_report_id=str(report_id)), connection)
    assert (await stored_call(connection, call))["duration_seconds"] == 120
    events = await outbox(connection, call)
    assert len(events) == 1 and events[0]["event_type"] == "call.finalized"


@database_test
async def test_tp19_timeout_does_not_change_finalized_or_live_calls(connection):
    call = await insert_call(connection)
    worker = consumer(connection)
    await worker.handle_event(report_event(call), connection)
    await worker.handle_event(event(call), connection)
    assert len(await outbox(connection, call, "call.finalized")) == 1
    for status in ["in_progress", "failed", "queued", "forwarding"]:
        other = await insert_call(connection, status=status)
        await worker.handle_event(event(other), connection)
        assert (await stored_call(connection, other))["status"] == status
        assert await outbox(connection, other) == []


@database_test
async def test_tp20_wrong_tenant_or_unknown_missing_call_is_acknowledged(connection):
    call = await insert_call(connection)
    worker = consumer(connection)
    await worker.handle_event(event(call, tenant=GLOBEX), connection)
    await worker.handle_event(event(dict(call) | {"id": uuid4()}), connection)
    assert (await stored_call(connection, call))["status"] == "ended"
    assert await outbox(connection, call) == []


@database_test
async def test_tp21_duplicate_missing_event_finalizes_once(connection):
    call = await insert_call(connection)
    worker = consumer(connection)
    missing = event(call)
    assert await worker._handle_once(missing) == "success"
    assert await worker._handle_once(missing) == "duplicate"
    assert len(await outbox(connection, call, "call.finalized")) == 1


@database_test
async def test_tp22_late_report_enriches_without_changing_billing_or_refinalizing(connection):
    call = await insert_call(connection)
    await finish(connection, call)
    late = report_event(call)
    await consumer(connection).handle_event(late, connection)
    stored = await stored_call(connection, call)
    assert (stored["status"], stored["duration_seconds"]) == ("finalized", 95)
    for field in ["summary", "transcript", "recording_url"]:
        assert stored[field] == late.payload[field]
    assert (
        await connection.fetchval(
            "SELECT count(*) FROM call_messages WHERE tenant_id=$1 AND call_id=$2",
            call["tenant_id"],
            call["id"],
        )
        == 2
    )
    assert len(await outbox(connection, call, "call.finalized")) == 1
    enriched = await outbox(connection, call, "call.report.enriched")
    assert len(enriched) == 1
    assert enriched[0]["causation_id"] == late.event_id
    assert enriched[0]["payload"] == dict(
        call_report_id=late.payload["call_report_id"],
        previous_status="finalized",
        summary_present=True,
        recording_present=True,
    )


@database_test
async def test_tp23_failed_call_keeps_null_billed_duration_and_existing_summary(connection):
    call = await insert_call(connection, status="failed", summary="Dispatcher note")
    before = REGISTRY.get_sample_value("late_report_duration_drift_seconds_sum") or 0
    await consumer(connection).handle_event(report_event(call, recording_url=None), connection)
    stored = await stored_call(connection, call)
    assert stored["status"] == "failed" and stored["duration_seconds"] is None
    assert stored["summary"] == "Dispatcher note"
    assert await outbox(connection, call, "call.finalized") == []
    enriched = await outbox(connection, call, "call.report.enriched")
    assert len(enriched) == 1
    assert enriched[0]["payload"]["previous_status"] == "failed"
    assert enriched[0]["payload"]["recording_present"] is False
    assert REGISTRY.get_sample_value("late_report_duration_drift_seconds_sum") == before + 120


@database_test
async def test_tp24_duplicate_late_report_enriches_once(connection):
    call = await insert_call(connection, status="finalized", duration=95)
    worker = consumer(connection)
    late = report_event(call)
    assert await worker._handle_once(late) == "success"
    assert await worker._handle_once(late) == "duplicate"
    assert len(await outbox(connection, call, "call.report.enriched")) == 1


@database_test
async def test_tp25_duration_drift_observes_difference_and_zero(connection):
    for reported, drift in [(120, 25), (95, 0)]:
        call = await insert_call(connection, status="finalized", duration=95)
        before_count = REGISTRY.get_sample_value("late_report_duration_drift_seconds_count") or 0
        before_sum = REGISTRY.get_sample_value("late_report_duration_drift_seconds_sum") or 0
        await consumer(connection).handle_event(report_event(call, duration_seconds=reported), connection)
        assert REGISTRY.get_sample_value("late_report_duration_drift_seconds_count") == before_count + 1
        assert REGISTRY.get_sample_value("late_report_duration_drift_seconds_sum") == before_sum + drift
        assert (await stored_call(connection, call))["duration_seconds"] == 95


@database_test
async def test_tp26_timely_report_still_finalizes_normally(connection):
    call = await insert_call(connection)
    await consumer(connection).handle_event(report_event(call), connection)
    stored = await stored_call(connection, call)
    assert (stored["status"], stored["duration_seconds"]) == ("finalized", 120)
    events = await outbox(connection, call)
    assert len(events) == 1 and events[0]["event_type"] == "call.finalized"


@database_test
async def test_tp27_wrong_tenant_report_still_raises_without_writes(connection):
    call = await insert_call(connection, status="finalized", duration=95)
    late = report_event(call)
    late.tenant_id = GLOBEX
    with pytest.raises(ValueError, match="[Uu]nknown call|[Cc]all.*not found|[Cc]all.*does not exist"):
        await consumer(connection).handle_event(late, connection)
    assert dict(await stored_call(connection, call)) == dict(call)
    assert await outbox(connection, call) == []


@database_test
async def test_tp28_ended_reason_decides_failed_or_transferred(connection):
    for reason, duration, status, outcome in [
        ("customer-did-not-answer", 30, "failed", "failed"),
        ("assistant-forwarded-call", 40, "finalized", "transferred"),
    ]:
        call = await insert_call(connection, reason=reason, ended=START + timedelta(seconds=duration))
        assert (await finish(connection, call))["status"] == status
        events = await outbox(connection, call, "call.finalized")
        assert len(events) == 1 and events[0]["payload"]["outcome"] == outcome


@database_test
async def test_tp29_existing_duration_and_locked_facts_win_over_event_snapshot(connection):
    call = await insert_call(connection, duration=7)
    await consumer(connection).handle_event(
        event(call, started_at=None, ended_at=None, ended_reason="error"), connection
    )
    assert (await stored_call(connection, call))["duration_seconds"] == 7
    events = await outbox(connection, call, "call.finalized")
    assert len(events) == 1
    assert events[0]["payload"]["duration_seconds"] == 7
    assert events[0]["payload"]["outcome"] == "completed"


@database_test
async def test_tp30_late_report_fills_empty_text_but_preserves_populated_fields(connection):
    call = await insert_call(
        connection,
        status="finalized",
        duration=95,
        reason="",
        summary="",
        transcript="Original",
        recording="http://original",
    )
    await consumer(connection).handle_event(
        report_event(
            call,
            started_at=(START - timedelta(days=1)).isoformat(),
            ended_at=(START + timedelta(days=1)).isoformat(),
            ended_reason="customer-ended-call",
        ),
        connection,
    )
    stored = await stored_call(connection, call)
    assert stored["summary"] == "Order late" and stored["ended_reason"] == "customer-ended-call"
    for field in ["started_at", "ended_at", "transcript", "recording_url"]:
        assert stored[field] == call[field]


@database_test
async def test_tp31_absent_report_duration_does_not_observe_drift(connection):
    call = await insert_call(connection, status="finalized", duration=95)
    before = [
        REGISTRY.get_sample_value("late_report_duration_drift_seconds_" + suffix)
        for suffix in ["count", "sum"]
    ]
    await consumer(connection).handle_event(report_event(call, duration_seconds=None), connection)
    assert [
        REGISTRY.get_sample_value("late_report_duration_drift_seconds_" + suffix)
        for suffix in ["count", "sum"]
    ] == before
    assert (await stored_call(connection, call))["duration_seconds"] == 95
    assert len(await outbox(connection, call, "call.report.enriched")) == 1


@database_test
async def test_unreadable_report_dates_do_not_stop_finalization(connection):
    call = await insert_call(connection)
    messages = [{"role": "user", "content": "help", "spoken_at": "yesterday"}]
    report = report_event(call, started_at="not-a-date", ended_at="32.13.2026", messages=messages)
    await consumer(connection).handle_event(report, connection)
    stored = await stored_call(connection, call)
    assert (stored["status"], stored["duration_seconds"]) == ("finalized", 120)
    # The hang-up facts we already had are kept.
    assert (stored["started_at"], stored["ended_at"]) == (call["started_at"], call["ended_at"])
    assert len(await outbox(connection, call, "call.finalized")) == 1


@database_test
async def test_conversation_with_unknown_duration_is_completed_and_bills_no_talk_time(connection):
    for unknown in [None, "", "a while"]:
        call = await insert_call(connection)
        await consumer(connection).handle_event(report_event(call, duration_seconds=unknown), connection)
        stored = await stored_call(connection, call)
        assert (stored["status"], stored["duration_seconds"]) == ("finalized", None)
        (finalized,) = await outbox(connection, call, "call.finalized")
        assert finalized["payload"]["outcome"] == "completed"

        metering = UsageMeteringConsumer(SavepointDatabase(connection), None, Settings(_env_file=None))
        await metering.handle_event(DomainEvent.from_dict(finalized), connection)
        assert await outbox(connection, call, "usage.recorded") == []


@database_test
async def test_unknown_duration_without_any_conversation_is_failed(connection):
    call = await insert_call(connection, started=None)
    report = report_event(call, duration_seconds=None, transcript=None, messages=[])
    await consumer(connection).handle_event(report, connection)
    assert (await stored_call(connection, call))["status"] == "failed"
    (finalized,) = await outbox(connection, call, "call.finalized")
    assert finalized["payload"]["outcome"] == "failed"
