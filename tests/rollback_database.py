"""
Run a test against the real Postgres without leaving rows behind.

Everything happens on one connection inside a transaction that is always rolled back;
the code under test gets a Database look-alike whose transactions are savepoints.
"""

import asyncio
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import asyncpg
import pytest

from shared.config import get_settings
from shared.database.connection import Database


class RollbackDatabase:
    """The parts of `Database` that services and repositories use, on one connection."""

    def __init__(self, connection: asyncpg.Connection):
        self.connection = connection
        self.fetch = connection.fetch
        self.fetchrow = connection.fetchrow
        self.fetchval = connection.fetchval
        self.execute = connection.execute

    @asynccontextmanager
    async def transaction(self):
        async with self.connection.transaction():
            yield self.connection


@asynccontextmanager
async def rollback_database():
    """Skip the test when Postgres is not running."""
    database = Database(get_settings().database_url, min_size=1, max_size=1)
    try:
        await asyncio.wait_for(database.connect(), 4)
    except (OSError, asyncpg.PostgresError, asyncio.TimeoutError):
        pytest.skip("Postgres is not reachable")
    try:
        async with database.pool.acquire() as connection:
            outer_transaction = connection.transaction()
            await outer_transaction.start()
            try:
                yield RollbackDatabase(connection)
            finally:
                await outer_transaction.rollback()
    finally:
        await database.close()


async def insert_tenant(database) -> UUID:
    tenant_id = uuid4()
    await database.execute(
        "INSERT INTO tenants (id, name, slug) VALUES ($1, 'Test tenant', $2)", tenant_id, f"test-{tenant_id}"
    )
    return tenant_id


async def insert_customer(database, tenant_id: UUID, email: str | None = None) -> UUID:
    return await database.fetchval(
        "INSERT INTO customers (tenant_id, full_name, phone_number, email) VALUES ($1, 'Test', $2, $3) RETURNING id",
        tenant_id,
        "+1" + str(uuid4().int)[:10],
        email,
    )
