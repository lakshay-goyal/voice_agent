"""Tenant-scoped unlocked reads and CRM done marker; rollback-only Postgres required."""

import asyncio
import os
from uuid import uuid4
import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.post_call_processor import repository
from shared.database.connection import Database
from shared.config import get_settings


def database_case(function):
    def run():
        async def scenario():
            database = Database(get_settings().database_url, min_size=1, max_size=1)
            try:
                await asyncio.wait_for(database.connect(), 4)
            except (OSError, asyncpg.PostgresError, asyncio.TimeoutError):
                pytest.skip("Postgres unavailable")
            try:
                async with database.pool.acquire() as connection:
                    transaction = connection.transaction()
                    await transaction.start()
                    try:
                        tenant, other, customer, call = [uuid4() for _ in range(4)]
                        for tid in (tenant, other):
                            await connection.execute(
                                "INSERT INTO tenants(id,name,slug) VALUES($1,'T11',$2)", tid, f"t11-{tid}"
                            )
                        phone = "+" + str(uuid4().int)[:14]
                        await connection.execute(
                            "INSERT INTO customers(id,tenant_id,full_name,phone_number) VALUES($1,$2,'T11',$3)",
                            customer,
                            tenant,
                            phone,
                        )
                        await connection.execute(
                            "INSERT INTO calls(id,tenant_id,customer_id,direction,status) VALUES($1,$2,$3,'inbound','finalized')",
                            call,
                            tenant,
                            customer,
                        )
                        await function(connection, tenant, other, call, phone)
                    finally:
                        await transaction.rollback()
            finally:
                await database.close()

        asyncio.run(scenario())

    run.__name__ = function.__name__
    return run


@database_case
async def test_tp13_pool_read_has_no_row_lock_but_locking_read_does(connection, tenant, other, call, phone):
    lock_sql = "SELECT mode FROM pg_locks WHERE pid=pg_backend_pid() AND relation='calls'::regclass AND mode='RowShareLock'"
    savepoint = connection.transaction()
    await savepoint.start()
    assert (await repository.read_finished_call(connection, tenant, call))["id"] == call
    assert await repository.read_finished_call(connection, other, call) is None
    assert await connection.fetchval(lock_sql) is None
    await savepoint.rollback()
    savepoint = connection.transaction()
    await savepoint.start()
    assert (await repository.lock_finished_call(connection, tenant, call))["id"] == call
    assert await connection.fetchval(lock_sql) == "RowShareLock"
    await savepoint.rollback()


@database_case
async def test_tp14_messages_and_crm_target_are_tenant_scoped(connection, tenant, other, call, phone):
    assert not await repository.call_has_messages(connection, tenant, call)
    await connection.execute(
        "INSERT INTO call_messages(tenant_id,call_id,position,role,content) VALUES($1,$2,0,'user','hi')",
        tenant,
        call,
    )
    assert await repository.call_has_messages(connection, tenant, call)
    assert not await repository.call_has_messages(connection, other, call)
    assert (await repository.read_crm_target(connection, tenant, call))["customer_phone"] == phone
    assert await repository.read_crm_target(connection, other, call) is None


@database_case
async def test_tp15_crm_marker_is_once_only_and_tenant_scoped(connection, tenant, other, call, phone):
    assert not await repository.mark_crm_synced(connection, other, call)
    assert (
        await connection.fetchval(
            "SELECT crm_synced_at FROM calls WHERE tenant_id=$1 AND id=$2", tenant, call
        )
        is None
    )
    assert await repository.mark_crm_synced(connection, tenant, call)
    timestamp = await connection.fetchval(
        "SELECT crm_synced_at FROM calls WHERE tenant_id=$1 AND id=$2", tenant, call
    )
    assert timestamp is not None
    assert not await repository.mark_crm_synced(connection, tenant, call)
    assert (
        await connection.fetchval(
            "SELECT crm_synced_at FROM calls WHERE tenant_id=$1 AND id=$2", tenant, call
        )
        == timestamp
    )


def test_t15_tp15_late_report_lock_joins_the_call_and_tenant():
    class RecordingConnection:
        async def fetchrow(self, query, *values):
            self.query = " ".join(query.split())
            self.values = values

    connection = RecordingConnection()
    tenant, call, report = [uuid4() for _ in range(3)]
    asyncio.run(repository.lock_late_report(connection, tenant, call, report))
    assert "call_reports.tenant_id = calls.tenant_id AND call_reports.call_id = calls.id" in connection.query
    assert "WHERE calls.tenant_id = $1 AND calls.id = $2 AND call_reports.id = $3" in connection.query
    assert connection.query.endswith("FOR UPDATE OF calls")
    assert connection.values == (tenant, call, report)


@database_case
async def test_t15_tp16_summary_replacement_is_distinct_post_processed_and_tenant_scoped(
    connection, tenant, other, call, phone
):
    assert not await repository.replace_call_summary(connection, tenant, call, "Order late")
    assert (
        await connection.fetchval("SELECT summary FROM calls WHERE tenant_id=$1 AND id=$2", tenant, call)
        is None
    )
    await connection.execute(
        "UPDATE calls SET post_processed_at=now() WHERE tenant_id=$1 AND id=$2", tenant, call
    )
    assert not await repository.replace_call_summary(connection, other, call, "Other")
    assert (
        await connection.fetchval("SELECT summary FROM calls WHERE tenant_id=$1 AND id=$2", tenant, call)
        is None
    )
    assert await repository.replace_call_summary(connection, tenant, call, "Order late")
    assert (
        await connection.fetchval("SELECT summary FROM calls WHERE tenant_id=$1 AND id=$2", tenant, call)
        == "Order late"
    )
    assert not await repository.replace_call_summary(connection, tenant, call, "Order late")
