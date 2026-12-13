"""Tenant-scoped tool ids and lossless migration; needs reachable Postgres (Docker)."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncpg
import pytest

from services.api_service.tools import repository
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


async def insert_tool(connection, tenant_id, key):
    return await repository.insert_tool_invocation(connection, tenant_id, None, key, "get_call_history", {})


def test_tp11_migration_is_repeatable_and_preserves_existing_rows():
    async def run():
        async with scenario(apply_migration=False) as connection:
            tenant_id = await add_tenant(connection)
            key = str(uuid4())
            await connection.execute(
                "INSERT INTO tool_invocations (tenant_id, provider_tool_call_id, tool_name) VALUES ($1, $2, 'get_call_history')",
                tenant_id,
                key,
            )
            call_id = await add_call(connection, tenant_id)
            await connection.execute(
                "INSERT INTO call_transfers (tenant_id, call_id, destination_number, provider_tool_call_id) VALUES ($1, $2, '+15550009999', $3)",
                tenant_id,
                call_id,
                key,
            )
            before = [
                await connection.fetchval(f"SELECT count(*) FROM {table}")
                for table in ("tool_invocations", "call_transfers")
            ]
            assert MIGRATION_PATH.exists(), "migration 016 is missing"
            for _ in range(2):
                try:
                    await connection.execute(MIGRATION_PATH.read_text())
                except asyncpg.LockNotAvailableError:
                    pytest.skip("dev database busy")
            for table, count in zip(("tool_invocations", "call_transfers"), before):
                assert await connection.fetchval(f"SELECT count(*) FROM {table}") == count
                indexes = await connection.fetch(
                    "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() AND tablename = $1",
                    table,
                )
                unique = [row["indexdef"] for row in indexes if "UNIQUE" in row["indexdef"]]
                assert any("(tenant_id, provider_tool_call_id)" in index for index in unique)
                assert not any("(provider_tool_call_id)" in index for index in unique)

    asyncio.run(run())


def test_tp12_two_tenants_can_store_the_same_provider_tool_id():
    async def run():
        async with scenario() as connection:
            tenants = [await add_tenant(connection), await add_tenant(connection)]
            key = str(uuid4())
            rows = [await insert_tool(connection, tenant, key) for tenant in tenants]
            assert rows[0]["id"] != rows[1]["id"]

    asyncio.run(run())


def test_tp13_repeated_tool_id_in_one_tenant_is_duplicate():
    async def run():
        async with scenario() as connection:
            tenant_id = await add_tenant(connection)
            key = str(uuid4())
            assert await insert_tool(connection, tenant_id, key) is not None
            assert await insert_tool(connection, tenant_id, key) is None
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM tool_invocations WHERE tenant_id = $1 AND provider_tool_call_id = $2",
                    tenant_id,
                    key,
                )
                == 1
            )

    asyncio.run(run())


def test_tp14_tool_result_cannot_cross_tenant_boundary():
    async def run():
        async with scenario() as connection:
            first, second = await add_tenant(connection), await add_tenant(connection)
            key = str(uuid4())
            row = await insert_tool(connection, first, key)
            await insert_tool(connection, second, key)
            await repository.mark_tool_succeeded(connection, first, row["id"], {"tenant": "first"})
            own = await repository.get_tool_invocation_by_provider_id(
                SavepointDatabase(connection), second, key
            )
            assert own["tenant_id"] == second
            assert own["status"] == "requested"
            assert own["result"] is None

    asyncio.run(run())
