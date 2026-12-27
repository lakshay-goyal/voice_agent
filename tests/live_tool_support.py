"""
Shared set-up for the live-tool tests: two fresh tenants inside a transaction that is rolled back.

Not a test file. Nothing written through `tool_scenario` survives, so the tests can run against
the developer's own Postgres. Without Postgres the tests skip.
"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

import asyncpg
import pytest

from services.api_service.tools.base_tool import ToolContext
from shared.config import Settings, get_settings
from shared.database.connection import Database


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


@dataclass
class TenantOnACall:
    """One tenant with a store, a customer and that customer's live call."""

    tenant_id: UUID
    customer_id: UUID
    call_id: UUID
    phone: str
    email: str
    store_id: str


@dataclass
class ToolScenario:
    """Two tenants whose customers have the SAME phone and e-mail, so a missing tenant filter shows."""

    database: SavepointDatabase
    settings: Settings
    first: TenantOnACall
    second: TenantOnACall

    def context(self, tenant: TenantOnACall, customer_id: UUID | None = None, **changes) -> ToolContext:
        values = {
            "database": self.database,
            "settings": self.settings,
            "tenant_id": tenant.tenant_id,
            "call_id": tenant.call_id,
            "customer_id": customer_id or tenant.customer_id,
            "agent_config_id": None,
            "correlation_id": str(tenant.call_id),
            "tool_invocation_id": uuid4(),
        }
        return ToolContext(**{**values, **changes})


def make_test_settings(**changes) -> Settings:
    values = {
        "service_name": "api-test",
        "embedding_provider": "hashing",
        "commerce_provider": "memory",
        "support_team_email": "platform-support@example.com",
        "mcp_token_secret": "test-mcp-secret-with-at-least-32-characters",
    }
    return Settings(_env_file=None, **{**values, **changes})


async def add_tenant_on_a_call(connection, phone: str, email: str) -> TenantOnACall:
    tenant_id = uuid4()
    store_id = f"store-{tenant_id}"
    await connection.execute(
        "INSERT INTO tenants (id, slug, name) VALUES ($1, $2, 'Live tool test')",
        tenant_id,
        f"tool-{tenant_id}",
    )
    await connection.execute(
        "INSERT INTO tenant_integrations (tenant_id, provider, external_account_id) VALUES ($1, 'commerce', $2)",
        tenant_id,
        store_id,
    )
    customer_id = await add_customer(connection, tenant_id, phone, email)
    call_id = await connection.fetchval(
        """
        INSERT INTO calls (tenant_id, customer_id, direction, status)
        VALUES ($1, $2, 'inbound', 'in_progress') RETURNING id
        """,
        tenant_id,
        customer_id,
    )
    return TenantOnACall(tenant_id, customer_id, call_id, phone, email, store_id)


async def add_customer(connection, tenant_id: UUID, phone: str, email: str | None) -> UUID:
    return await connection.fetchval(
        """
        INSERT INTO customers (tenant_id, full_name, phone_number, email)
        VALUES ($1, 'Test Customer', $2, $3) RETURNING id
        """,
        tenant_id,
        phone,
        email,
    )


def moment(day: int) -> datetime:
    """A fixed day in November 2026."""
    return datetime(2026, 11, day, 12, 0, tzinfo=timezone.utc)


@asynccontextmanager
async def tool_scenario(**settings_changes):
    database = Database(get_settings().database_url, max_size=1)
    try:
        await asyncio.wait_for(database.connect(), timeout=5)
    except (OSError, asyncio.TimeoutError, asyncpg.PostgresError) as error:
        pytest.skip(f"Postgres unavailable: {type(error).__name__}")
    try:
        async with database.pool.acquire() as connection:
            transaction = connection.transaction()
            await transaction.start()
            try:
                phone, email = "+15557770001", "robin@example.com"
                yield ToolScenario(
                    database=SavepointDatabase(connection),
                    settings=make_test_settings(**settings_changes),
                    first=await add_tenant_on_a_call(connection, phone, email),
                    second=await add_tenant_on_a_call(connection, phone, email),
                )
            finally:
                await transaction.rollback()
    finally:
        await database.close()
