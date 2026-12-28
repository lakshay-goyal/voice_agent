"""Prove missing-report selection and forwarding timeouts against Postgres; Docker needed."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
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


@database_test
async def test_batch_limit_holds_when_postgres_reruns_the_subquery(connection):
    # Leave only the plan that evaluates a subquery once per row; statistics can pick it any day.
    for method in ["hashjoin", "mergejoin", "material", "hashagg", "sort", "indexscan", "bitmapscan"]:
        await connection.execute(f"SET LOCAL enable_{method} = off")
    for _ in range(5):
        await insert_call(connection)
        await insert_call(connection, status="in_progress", age=61)
    assert len(await mark(connection, limit=2)) == 2
    failed = await call_repository.fail_calls_missing_webhooks(connection, 10, 60, "timeout", 2)
    assert len(failed) == 2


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


class SavepointDatabase:
    """Expose uncommitted fixtures while counting only application transactions."""

    def __init__(self, connection):
        self.connection = connection
        self.open_transactions = 0
        self.transactions = 0

    async def fetch(self, *args):
        assert self.open_transactions == 0
        return await self.connection.fetch(*args)

    async def execute(self, *args):
        return await self.connection.execute(*args)

    @asynccontextmanager
    async def transaction(self):
        self.transactions += 1
        async with self.connection.transaction():
            self.open_transactions += 1
            try:
                yield self.connection
            finally:
                self.open_transactions -= 1


@database_test
async def test_t10_tp11_silent_candidate_read_is_nonmutating(connection):
    database = SavepointDatabase(connection)
    ringing = await insert_call(connection, status="ringing")
    forwarding = await insert_call(connection, status="forwarding", age=61)
    excluded = [
        await insert_call(connection, status="in_progress", age=30),
        await insert_call(connection, age=120),
        await insert_call(connection, status="ringing"),
        await insert_call(connection, status="queued", job=True),
    ]
    await insert_report(connection, excluded[2])
    await connection.execute("UPDATE calls SET provider_call_id=NULL WHERE id=$1", excluded[3]["id"])
    await connection.execute("UPDATE call_jobs SET status='dialing' WHERE id=$1", excluded[3]["call_job_id"])
    rows = await call_repository.find_calls_missing_webhooks(database, 10, 60, 100000)
    for call in [ringing, forwarding]:
        row = next(row for row in rows if row["id"] == call["id"])
        assert row["status"] == call["status"] and row["provider_call_id"] == call["provider_call_id"]
        assert (await stored_call(connection, call))["updated_at"] == call["updated_at"]
    assert all(not includes(rows, call) for call in excluded)
    await call_repository.insert_provider_ended_marker(ACME, connection, ringing["id"], {})
    assert not includes(await call_repository.find_calls_missing_webhooks(database, 10, 60, 100000), ringing)
    assert database.transactions == 0


@database_test
async def test_t10_tp12_fail_is_tenant_and_call_scoped(connection):
    first = await insert_call(connection, status="ringing")
    second = await insert_call(connection, status="ringing")
    assert includes(
        await call_repository.fail_calls_missing_webhooks(
            connection, 10, 60, "missed_webhook_timeout", 1, tenant_id=ACME, call_id=first["id"]
        ),
        first,
    )
    assert (await stored_call(connection, first))["status"] == "failed"
    assert (
        await call_repository.fail_calls_missing_webhooks(
            connection, 10, 60, "timeout", 1, tenant_id=GLOBEX, call_id=second["id"]
        )
        == []
    )
    assert (await stored_call(connection, second))["status"] == "ringing"
    await connection.execute("UPDATE calls SET status='ended' WHERE id=$1", second["id"])
    assert (
        await call_repository.fail_calls_missing_webhooks(
            connection, 10, 60, "timeout", 1, tenant_id=ACME, call_id=second["id"]
        )
        == []
    )


@database_test
async def test_t10_tp13_report_candidates_and_scoped_mark(connection):
    first, second, recent = [await insert_call(connection, age=age) for age in [11, 11, 5]]
    database = SavepointDatabase(connection)
    rows = await call_repository.find_reports_missing(database, 10, 100000)
    assert includes(rows, first) and includes(rows, second) and not includes(rows, recent)
    assert (
        next(row for row in rows if row["id"] == first["id"])["provider_call_id"] == first["provider_call_id"]
    )
    assert includes(
        await call_repository.mark_reports_missing(connection, 10, 1, tenant_id=ACME, call_id=first["id"]),
        first,
    )
    assert not includes(await call_repository.find_reports_missing(database, 10, 100000), first)
    assert (await stored_call(connection, second))["report_missing_at"] is None
    assert (
        await call_repository.mark_reports_missing(connection, 10, 1, tenant_id=GLOBEX, call_id=second["id"])
        == []
    )
    await insert_report(connection, second)
    assert (
        await call_repository.mark_reports_missing(connection, 10, 1, tenant_id=ACME, call_id=second["id"])
        == []
    )


@database_test
async def test_t10_tp14_ended_marker_once_for_live_tenant_call(connection):
    from services.api_service.webhooks.normalizer import build_call_event_key

    call = await insert_call(connection, status="ringing")
    raw = {"source": "provider_status_poll", "status": "ended"}
    assert await call_repository.insert_provider_ended_marker(ACME, connection, call["id"], raw)
    assert not await call_repository.insert_provider_ended_marker(ACME, connection, call["id"], raw)
    row = await connection.fetchrow(
        "SELECT * FROM inbox_events WHERE provider='vapi' AND provider_event_key=$1",
        build_call_event_key(str(call["id"]), "call.ended"),
    )
    assert row["raw_payload"] == raw and str(row["tenant_id"]) == ACME and row["message_type"] == "call.ended"
    for status, tenant in [("finalized", ACME), ("ringing", GLOBEX)]:
        other = await insert_call(connection, status=status)
        assert not await call_repository.insert_provider_ended_marker(tenant, connection, other["id"], raw)
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM inbox_events WHERE provider_event_key=$1",
                build_call_event_key(str(other["id"]), "call.ended"),
            )
            == 0
        )


@database_test
async def test_t10_tp15_touch_checks_tenant_and_read_status(connection):
    call = await insert_call(connection, status="in_progress", age=61)
    assert await call_repository.touch_active_call(ACME, connection, call["id"], "in_progress")
    stored = await stored_call(connection, call)
    assert stored["status"] == "in_progress"
    assert abs((stored["updated_at"] - await connection.fetchval("SELECT now()")).total_seconds()) < 5
    for tenant, status in [(ACME, "ringing"), (GLOBEX, "in_progress")]:
        assert not await call_repository.touch_active_call(tenant, connection, call["id"], status)
        assert (await stored_call(connection, call))["updated_at"] == stored["updated_at"]


@database_test
async def test_t10_tp35_candidates_oldest_first(connection):
    # Private tables keep restrictive limits deterministic without locking live calls.
    # The database_test outer rollback removes this schema and all fixture rows.
    schema = "spec10_order_" + uuid4().hex
    await connection.execute('CREATE SCHEMA "' + schema + '"')
    for table in ("calls", "call_jobs", "inbox_events", "call_reports"):
        await connection.execute(
            'CREATE TABLE "'
            + schema
            + '".'
            + table
            + " (LIKE public."
            + table
            + " INCLUDING DEFAULTS INCLUDING CONSTRAINTS)"
        )
    await connection.execute('SET LOCAL search_path TO "' + schema + '", public')
    database = SavepointDatabase(connection)
    for status, find in [
        ("ringing", call_repository.find_calls_missing_webhooks),
        ("ended", call_repository.find_reports_missing),
    ]:
        calls = [await insert_call(connection, status=status, age=age) for age in [12, 30, 20]]
        args = (10, 60, 2) if status == "ringing" else (10, 2)
        rows = await find(database, *args)
        assert [row["id"] for row in rows] == [calls[1]["id"], calls[2]["id"]]
        for call in calls:
            assert (await stored_call(connection, call))["updated_at"] == call["updated_at"]


def test_t10_tp31_ended_marker_skips_locked_call():
    async def scenario():
        try:
            first = await asyncpg.connect(get_settings().database_url, timeout=3)
        except (OSError, asyncpg.PostgresError, asyncio.TimeoutError):
            pytest.skip("Postgres unavailable")
        second = None
        schema = "spec10_" + uuid4().hex
        try:
            await first.execute('CREATE SCHEMA "' + schema + '"')
            await first.execute('SET search_path TO "' + schema + '"')
            await first.execute(
                "CREATE TABLE calls(id UUID PRIMARY KEY,tenant_id UUID,status TEXT); CREATE TABLE inbox_events(id UUID DEFAULT gen_random_uuid(),provider TEXT,provider_event_key TEXT,message_type TEXT,raw_payload JSONB,tenant_id UUID,UNIQUE(provider,provider_event_key))"
            )
            call_id = uuid4()
            await first.execute("INSERT INTO calls VALUES($1,$2,'ringing')", call_id, ACME)
            second = await asyncpg.connect(get_settings().database_url, timeout=3)
            await second.execute('SET search_path TO "' + schema + '"')
            await _setup_connection(second)
            async with first.transaction():
                await first.fetchrow("SELECT * FROM calls WHERE id=$1 FOR UPDATE", call_id)
                async with second.transaction():
                    await second.execute("SET LOCAL statement_timeout='2s'")
                    assert not await call_repository.insert_provider_ended_marker(ACME, second, call_id, {})
                assert await first.fetchval("SELECT count(*) FROM inbox_events") == 0
            assert await call_repository.insert_provider_ended_marker(ACME, second, call_id, {})
        finally:
            if second is not None:
                await second.close()
            await first.execute('DROP SCHEMA "' + schema + '" CASCADE')
            await first.close()

    asyncio.run(scenario())
