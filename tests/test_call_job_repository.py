"""Prove capped recovery SQL and tenancy; Postgres cases use rolled-back private temp tables."""

import asyncio
import os
from uuid import uuid4

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.call_dispatcher import call_job_repository as jobs
from tests.test_call_repository import ACME, GLOBEX, database_test


async def recovery_tables(connection):
    """Shadow shared tables so candidate scans never lock or modify running-stack rows."""
    for name in ("call_jobs", "calls", "outbox_events"):
        await connection.execute(
            f"CREATE TEMP TABLE {name} (LIKE public.{name} INCLUDING ALL) ON COMMIT DROP"
        )


async def recovery_job(connection, resets=None, tenant=ACME, status="claimed", age=6, call_status=None):
    row = await connection.fetchrow(
        """INSERT INTO call_jobs (tenant_id,customer_id,reason,status,claimed_at,attempts)
           VALUES ($1,$2,'Recovery test',$3,now()-make_interval(mins=>$4),2) RETURNING *""",
        tenant,
        uuid4(),
        status,
        age,
    )
    if resets is not None:
        await connection.execute("UPDATE call_jobs SET recovery_resets=$2 WHERE id=$1", row["id"], resets)
    if call_status:
        call_id = await connection.fetchval(
            "INSERT INTO calls (tenant_id,direction,status,call_job_id) VALUES ($1,'outbound',$2,$3) RETURNING id",
            tenant,
            call_status,
            row["id"],
        )
        await connection.execute("UPDATE call_jobs SET call_id=$2 WHERE id=$1", row["id"], call_id)
    return dict(await connection.fetchrow("SELECT * FROM call_jobs WHERE id=$1", row["id"]))


async def job_state(connection, row):
    return dict(
        await connection.fetchrow(
            "SELECT * FROM call_jobs WHERE id=$1 AND tenant_id=$2", row["id"], row["tenant_id"]
        )
    )


@database_test
async def test_t16_tp03_migration_default_not_null_and_nonnegative(connection):
    column = await connection.fetchrow(
        """SELECT is_nullable,data_type FROM information_schema.columns
           WHERE table_schema='public' AND table_name='call_jobs' AND column_name='recovery_resets'"""
    )
    assert column is not None, "migration must add recovery_resets"
    assert dict(column) == {"is_nullable": "NO", "data_type": "integer"}
    await recovery_tables(connection)
    row = await recovery_job(connection)
    assert row["recovery_resets"] == 0
    with pytest.raises(asyncpg.CheckViolationError):
        async with connection.transaction():
            await connection.execute("UPDATE call_jobs SET recovery_resets=-1 WHERE id=$1", row["id"])
    with pytest.raises(asyncpg.NotNullViolationError):
        async with connection.transaction():
            await connection.execute("UPDATE call_jobs SET recovery_resets=NULL WHERE id=$1", row["id"])


@database_test
async def test_t16_tp04_selects_only_old_claims_oldest_first_with_limit(connection):
    await recovery_tables(connection)
    old = await recovery_job(connection, resets=2, age=9)
    stale = await recovery_job(connection, resets=1)
    await recovery_job(connection, resets=0, age=3)
    await recovery_job(connection, resets=0, status="pending")
    selected = await jobs.lock_stuck_claimed_jobs(connection, 5, 100000)
    assert [row["id"] for row in selected] == [old["id"], stale["id"]]
    assert selected[0] == {
        key: old[key] for key in ("id", "tenant_id", "call_id", "attempts", "recovery_resets")
    }
    assert [row["id"] for row in await jobs.lock_stuck_claimed_jobs(connection, 5, 1)] == [old["id"]]


@database_test
async def test_t16_tp05_reset_and_call_failure_recheck_tenant_and_status(connection):
    await recovery_tables(connection)
    old = await recovery_job(connection, resets=2)
    result = await jobs.reset_claimed_job(ACME, connection, old["id"])
    stored = await job_state(connection, old)
    assert result["recovery_resets"] == stored["recovery_resets"] == 3
    assert stored["status"] == "pending"
    assert stored["attempts"] == old["attempts"]
    assert abs((stored["scheduled_at"] - await connection.fetchval("SELECT now()")).total_seconds()) < 5
    assert stored["last_error"] == "reset by recovery: stuck in claimed"
    assert await jobs.reset_claimed_job(ACME, connection, old["id"]) is None
    foreign = await recovery_job(connection, resets=0, call_status="queued")
    assert await jobs.reset_claimed_job(GLOBEX, connection, foreign["id"]) is None
    assert await job_state(connection, foreign) == foreign
    assert await jobs.fail_undialed_call(GLOBEX, connection, foreign["call_id"]) is False
    assert await jobs.fail_undialed_call(ACME, connection, foreign["call_id"]) is True
    call = await connection.fetchrow("SELECT * FROM calls WHERE id=$1", foreign["call_id"])
    assert (call["status"], call["ended_reason"]) == ("failed", "error")
    live = await recovery_job(connection, resets=3, call_status="in_progress")
    assert await jobs.fail_undialed_call(ACME, connection, live["call_id"]) is False
    assert await connection.fetchval("SELECT status FROM calls WHERE id=$1", live["call_id"]) == "in_progress"


class RecoveryRecordingConnection:
    """Capture SQL and return database-shaped rows without Docker."""

    def __init__(self):
        self.operations = []

    async def fetch(self, sql, *args):
        self.operations.append((" ".join(sql.split()), args))
        return [{"id": "job"}]

    async def fetchrow(self, sql, *args):
        self.operations.append((" ".join(sql.split()), args))
        return {"id": "job"}


def test_t16_tp06_lock_and_write_sql_preserve_overlap_and_tenant_guards():
    connection = RecoveryRecordingConnection()

    async def scenario():
        assert await jobs.lock_stuck_claimed_jobs(connection, 5, 100) == [{"id": "job"}]
        assert await jobs.reset_claimed_job("tenant", connection, "job") == {"id": "job"}
        assert await jobs.fail_undialed_call("tenant", connection, "call") is True

    asyncio.run(scenario())
    lock, reset, fail = [sql for sql, args in connection.operations]
    assert "status = 'claimed'" in lock
    assert "ORDER BY claimed_at" in lock and "LIMIT $2" in lock and "FOR UPDATE SKIP LOCKED" in lock
    assert "tenant_id = $2" in reset and "status = 'claimed'" in reset
    assert "tenant_id = $2" in fail and "status IN ('queued', 'ringing')" in fail


@database_test
async def test_only_the_dialed_job_of_this_tenant_and_call_is_failed(connection):
    await recovery_tables(connection)
    dialed = await recovery_job(connection, status="dialed", call_status="failed")
    other_call = uuid4()
    assert await jobs.fail_dialed_job(GLOBEX, connection, dialed["id"], dialed["call_id"], "x") is False
    assert await jobs.fail_dialed_job(ACME, connection, dialed["id"], other_call, "x") is False
    assert await job_state(connection, dialed) == dialed
    assert await jobs.fail_dialed_job(ACME, connection, dialed["id"], dialed["call_id"], "timeout") is True
    stored = await job_state(connection, dialed)
    assert (stored["status"], stored["last_error"]) == ("failed", "timeout")
    for status in ("pending", "claimed", "dialing", "completed"):
        job = await recovery_job(connection, status=status, call_status="failed")
        assert await jobs.fail_dialed_job(ACME, connection, job["id"], job["call_id"], "x") is False
        assert (await job_state(connection, job))["status"] == status
