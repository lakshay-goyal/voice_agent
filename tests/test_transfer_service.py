"""Transfers isolate provider tool ids while preserving open-transfer guards; needs Postgres."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncpg
import pytest

from services.api_service.transfers import repository
from services.api_service.transfers.service import request_transfer
from shared.config import get_settings
from shared.database.connection import Database

MIGRATION_PATH = Path(__file__).resolve().parents[1] / "db/migrations/016_tenant_scoped_tool_call_ids.sql"
# Before execute creates the migration, exercise the intended schema inside our rollback only.
MIGRATION_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_tool_invocations_tenant_provider_tool_call_id
    ON tool_invocations (tenant_id, provider_tool_call_id);
ALTER TABLE tool_invocations DROP CONSTRAINT IF EXISTS tool_invocations_provider_tool_call_id_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_call_transfers_tenant_provider_tool_call_id
    ON call_transfers (tenant_id, provider_tool_call_id);
ALTER TABLE call_transfers DROP CONSTRAINT IF EXISTS call_transfers_provider_tool_call_id_key;
"""


class SavepointDatabase:
    """Run application transactions as savepoints on the test's uncommitted connection."""

    def __init__(self, connection):
        self.connection = connection

    @asynccontextmanager
    async def transaction(self):
        async with self.connection.transaction():
            yield self.connection

    async def fetch(self, query, *arguments):
        return await self.connection.fetch(query, *arguments)

    async def fetchrow(self, query, *arguments):
        return await self.connection.fetchrow(query, *arguments)

    async def fetchval(self, query, *arguments):
        return await self.connection.fetchval(query, *arguments)

    async def execute(self, query, *arguments):
        return await self.connection.execute(query, *arguments)


@asynccontextmanager
async def scenario(apply_migration=True):
    database = Database(get_settings().database_url, max_size=1)
    try:
        await asyncio.wait_for(database.connect(), timeout=5)
    except (OSError, asyncio.TimeoutError, asyncpg.PostgresConnectionError) as error:
        pytest.skip(f"Postgres unavailable: {type(error).__name__}")
    try:
        async with database.pool.acquire() as connection:
            transaction = connection.transaction()
            await transaction.start()
            try:
                await connection.execute("SET LOCAL lock_timeout = '3s'")
                if apply_migration:
                    try:
                        await connection.execute(
                            MIGRATION_PATH.read_text() if MIGRATION_PATH.exists() else MIGRATION_SQL
                        )
                    except asyncpg.LockNotAvailableError:
                        pytest.skip("dev database busy")
                yield connection
            finally:
                await transaction.rollback()
    finally:
        await database.close()


async def add_tenant(connection):
    tenant_id = uuid4()
    await connection.execute(
        "INSERT INTO tenants (id, slug, name) VALUES ($1, $2, 'T03 test')", tenant_id, f"t03-{tenant_id}"
    )
    return tenant_id


async def add_call(connection, tenant_id):
    return await connection.fetchval(
        "INSERT INTO calls (tenant_id, direction) VALUES ($1, 'inbound') RETURNING id", tenant_id
    )


async def setup_transfer(connection):
    tenant_id = await add_tenant(connection)
    await connection.execute(
        "INSERT INTO transfer_destinations (tenant_id, name, phone_number, is_default) VALUES ($1, 'Support', '+15550009999', true)",
        tenant_id,
    )
    return tenant_id, await add_call(connection, tenant_id)


async def request(connection, tenant_id, call_id, key):
    return await request_transfer(connection, tenant_id, call_id, None, "help", key, "api-test")


def test_tp15_same_tool_id_can_transfer_calls_in_two_tenants():
    async def run():
        async with scenario() as connection:
            key = str(uuid4())
            results = []
            for _ in range(2):
                tenant_id, call_id = await setup_transfer(connection)
                result = await request(connection, tenant_id, call_id, key)
                assert result.is_new
                assert result.transfer["tenant_id"] == tenant_id
                assert (
                    result.destination_number
                    == (await repository.get_default_destination(connection, tenant_id))["phone_number"]
                )
                results.append(result)
            assert results[0].transfer["id"] != results[1].transfer["id"]
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM call_transfers WHERE provider_tool_call_id = $1", key
                )
                == 2
            )

    asyncio.run(run())


def test_tp16_same_tenant_reuses_transfer_and_emits_once():
    async def run():
        async with scenario() as connection:
            tenant_id, call_id = await setup_transfer(connection)
            key = str(uuid4())
            first = await request(connection, tenant_id, call_id, key)
            second = await request(connection, tenant_id, call_id, key)
            assert first.is_new and not second.is_new
            assert first.transfer["id"] == second.transfer["id"]
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM call_transfers WHERE tenant_id = $1 AND provider_tool_call_id = $2",
                    tenant_id,
                    key,
                )
                == 1
            )
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM outbox_events WHERE tenant_id = $1 AND envelope->>'call_id' = $2 AND event_type = 'call.transfer_requested'",
                    tenant_id,
                    str(call_id),
                )
                == 1
            )

    asyncio.run(run())


def test_tp23_null_tool_ids_allow_distinct_calls_and_guard_one_open_transfer():
    async def run():
        async with scenario() as connection:
            tenant_id, first_call = await setup_transfer(connection)
            second_call = await add_call(connection, tenant_id)
            first = await request(connection, tenant_id, first_call, None)
            second = await request(connection, tenant_id, second_call, None)
            assert first.is_new and second.is_new
            assert first.transfer["id"] != second.transfer["id"]
            duplicate = await repository.insert_transfer(
                connection,
                tenant_id,
                first_call,
                first.transfer["destination_id"],
                first.destination_number,
                "retry",
                None,
            )
            assert duplicate is None

    asyncio.run(run())
