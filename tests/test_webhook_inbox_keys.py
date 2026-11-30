"""Webhook inbox retries, transcript identity and web-call registration; needs Postgres."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncpg
import pytest

from services.api_service.tools.gateway import ToolGateway
from services.api_service.tools.registry import create_tool_registry
from services.api_service.webhooks.handlers import VapiWebhookHandler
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


async def tenant_line(connection):
    tenant_id = await add_tenant(connection)
    line_id = f"t03-line-{uuid4()}"
    await connection.execute(
        "INSERT INTO tenant_phone_numbers (tenant_id, phone_number, provider_phone_number_id) VALUES ($1, $2, $3)",
        tenant_id,
        f"+{uuid4().int % 10**14:014}",
        line_id,
    )
    await connection.execute(
        "INSERT INTO agent_configs (tenant_id, name, system_prompt, first_message, enabled_tools, is_default) VALUES ($1, 'T03', 'help', 'hello', $2, true)",
        tenant_id,
        ["get_call_history"],
    )
    await connection.execute(
        "INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed) VALUES ($1, 'get_call_history', true)",
        tenant_id,
    )
    return tenant_id, {"id": f"t03-call-{uuid4()}", "type": "inboundPhoneCall", "phoneNumberId": line_id}


def handler_for(connection):
    database = SavepointDatabase(connection)
    settings = get_settings()
    return VapiWebhookHandler(database, settings, ToolGateway(database, create_tool_registry(), settings))


async def inbox_count(connection, tenant_id, call, kind):
    return await connection.fetchval(
        "SELECT count(*) FROM inbox_events WHERE tenant_id = $1 AND message_type = $2 AND raw_payload->'message'->'call'->>'id' = $3",
        tenant_id,
        kind,
        call["id"],
    )


def test_tp18_retried_ringing_stores_one_inbox_row():
    async def run():
        async with scenario() as connection:
            tenant_id, call = await tenant_line(connection)
            handler = handler_for(connection)
            for timestamp in (1000, 2000):
                assert await handler.handle(
                    {
                        "message": {
                            "type": "status-update",
                            "call": call,
                            "status": "ringing",
                            "timestamp": timestamp,
                        }
                    }
                ) == {"ok": True}
            assert await inbox_count(connection, tenant_id, call, "status-update") == 1

    asyncio.run(run())


def test_tp19_transcripts_without_timestamp_keep_distinct_content():
    async def run():
        async with scenario() as connection:
            tenant_id, call = await tenant_line(connection)
            handler = handler_for(connection)
            for transcript, count in (("hello", 1), ("goodbye", 2), ("hello", 2)):
                assert await handler.handle(
                    {"message": {"type": "transcript", "call": call, "transcript": transcript}}
                ) == {"ok": True}
                assert await inbox_count(connection, tenant_id, call, "transcript") == count

    asyncio.run(run())


def test_tp20_web_call_registers_inbound_and_emits_received_once():
    async def run():
        async with scenario() as connection:
            tenant_id, call = await tenant_line(connection)
            call["type"] = "webCall"
            handler = handler_for(connection)
            body = {"message": {"type": "status-update", "call": call, "status": "ringing"}}
            await handler.handle(body)
            await handler.handle(body)
            stored = await connection.fetchrow(
                "SELECT id, direction FROM calls WHERE tenant_id = $1 AND provider_call_id = $2",
                tenant_id,
                call["id"],
            )
            assert stored["direction"] == "inbound"
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM outbox_events WHERE tenant_id = $1 AND envelope->>'call_id' = $2 AND event_type = 'call.received'",
                    tenant_id,
                    str(stored["id"]),
                )
                == 1
            )

    asyncio.run(run())
