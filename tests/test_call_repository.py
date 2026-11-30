"""Prove missing-report selection and forwarding timeouts against Postgres; Docker needed."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from shared.config import get_settings
from shared.database.connection import _setup_connection

from services.call_dispatcher import call_repository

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


async def fail(connection):
    return await call_repository.fail_calls_missing_webhooks(
        connection, 10, 60, "missed_webhook_timeout", 100000
    )


async def mark(connection, limit=100000):
    return await call_repository.mark_reports_missing(connection, 10, limit)


def includes(rows, call):
    return any(row["id"] == call["id"] for row in rows)


@database_test
async def test_tp07_stale_forwarding_fails_but_recent_forwarding_stays(connection):
    stale = await insert_call(connection, status="forwarding", age=61)
    recent = await insert_call(connection, status="forwarding", age=30)
    rows = await fail(connection)
    assert includes(rows, stale) and not includes(rows, recent)
    stored = await stored_call(connection, stale)
    assert (stored["status"], stored["ended_reason"]) == ("failed", "missed_webhook_timeout")
    assert (await stored_call(connection, recent))["status"] == "forwarding"


@database_test
async def test_tp08_pending_ended_event_protects_forwarding(connection):
    call = await insert_call(connection, status="forwarding", age=61)
    await connection.execute(
        """INSERT INTO inbox_events (tenant_id,provider,provider_event_key,message_type,raw_payload)
        VALUES ($1,'vapi',$2,'status-update','{}')""",
        call["tenant_id"],
        f"call-event:{call['id']}:call.ended",
    )
    assert not includes(await fail(connection), call)
    assert (await stored_call(connection, call))["status"] == "forwarding"


@database_test
async def test_tp09_hung_up_call_is_never_failed_by_dispatcher(connection):
    call = await insert_call(connection, age=120)
    assert not includes(await fail(connection), call)
    assert (await stored_call(connection, call))["status"] == "ended"


@database_test
async def test_tp10_missing_marker_keeps_status_and_original_update_time(connection):
    call = await insert_call(connection, job=True)
    rows = await mark(connection)
    row = next(row for row in rows if row["id"] == call["id"])
    for key in ["tenant_id", "call_job_id", "started_at", "ended_at", "ended_reason"]:
        assert row[key] == call[key]
    stored = await stored_call(connection, call)
    assert stored["report_missing_at"] is not None
    assert stored["updated_at"] == call["updated_at"]
    assert stored["status"] == "ended"


@database_test
async def test_tp11_recent_reported_and_nonended_calls_are_untouched(connection):
    calls = [
        await insert_call(connection, age=5),
        await insert_call(connection),
        await insert_call(connection, status="finalized", age=60),
        await insert_call(connection, status="forwarding", age=60),
    ]
    await insert_report(connection, calls[1])
    rows = await mark(connection)
    for call in calls:
        assert not includes(rows, call)
        assert (await stored_call(connection, call))["report_missing_at"] is None


@database_test
async def test_tp12_marking_is_once_per_call_and_tenant_is_preserved(connection):
    calls = [await insert_call(connection, tenant=tenant) for tenant in [ACME, GLOBEX]]
    first = await mark(connection)
    second = await mark(connection)
    for call in calls:
        assert includes(first, call) and not includes(second, call)
        assert next(row for row in first if row["id"] == call["id"])["tenant_id"] == call["tenant_id"]


@database_test
async def test_tp32_report_marking_respects_the_batch_limit(connection):
    calls = [await insert_call(connection) for _ in range(3)]
    rows = await mark(connection, limit=2)
    assert len(rows) == 2
    # Other stale dev rows may use slots; at least one fixture must remain untouched.
    marked = [await stored_call(connection, call) for call in calls]
    assert sum(row["report_missing_at"] is not None for row in marked) <= 2


def test_tp33_concurrent_marking_skips_locked_call_and_emits_it_once():
    """Use a disposable schema: committed fixture metadata never reaches live business tables."""

    async def scenario():
        try:
            first = await asyncpg.connect(get_settings().database_url, timeout=3)
        except (OSError, asyncpg.PostgresError, asyncio.TimeoutError):
            pytest.skip("Postgres unavailable")
        second = None
        schema = "spec05_" + uuid4().hex
        # schema is generated here, never from external input.
        try:
            await first.execute('CREATE SCHEMA "' + schema + '"')
            await first.execute('SET search_path TO "' + schema + '"')
            await first.execute("""CREATE TABLE calls (
                id UUID PRIMARY KEY, tenant_id UUID, call_job_id UUID, started_at TIMESTAMPTZ,
                ended_at TIMESTAMPTZ, ended_reason TEXT, status TEXT, updated_at TIMESTAMPTZ,
                report_missing_at TIMESTAMPTZ);
                CREATE TABLE call_reports (tenant_id UUID, call_id UUID)""")
            call_id = uuid4()
            await first.execute(
                """INSERT INTO calls (id,tenant_id,status,updated_at)
                VALUES ($1,$2,'ended',now()-interval '11 minutes')""",
                call_id,
                ACME,
            )
            second = await asyncpg.connect(get_settings().database_url, timeout=3)
            await second.execute('SET search_path TO "' + schema + '"')
            async with first.transaction():
                await first.fetchrow("SELECT * FROM calls WHERE id=$1 FOR UPDATE", call_id)
                async with second.transaction():
                    await second.execute("SET LOCAL statement_timeout='2s'")
                    assert await mark(second) == []
                assert includes(await mark(first), {"id": call_id})
            async with second.transaction():
                assert await mark(second) == []
        finally:
            if second is not None:
                await second.close()
            await first.execute('DROP SCHEMA "' + schema + '" CASCADE')
            await first.close()

    asyncio.run(scenario())
