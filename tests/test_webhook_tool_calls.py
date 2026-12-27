"""Full webhook tool path reuses tenant-scoped answers; needs reachable Postgres."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncpg
import pytest

from services.api_service.tools import gateway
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


def test_tp17_two_tenants_execute_same_tool_id_and_retry_own_answer():
    async def run():
        async with scenario() as connection:
            handler = handler_for(connection)
            key = str(uuid4())
            bodies, answers = [], []
            for _ in range(2):
                tenant_id, call = await tenant_line(connection)
                body = {
                    "message": {
                        "type": "tool-calls",
                        "call": call,
                        "toolCallList": [
                            {"id": key, "function": {"name": "get_call_history", "arguments": {}}}
                        ],
                    }
                }
                answer = await handler.handle(body)
                assert "result" in answer["results"][0]
                assert "error" not in answer["results"][0]
                invocation = await connection.fetchrow(
                    "SELECT * FROM tool_invocations WHERE tenant_id = $1 AND provider_tool_call_id = $2",
                    tenant_id,
                    key,
                )
                assert invocation["call_id"] == await connection.fetchval(
                    "SELECT id FROM calls WHERE tenant_id = $1 AND provider_call_id = $2",
                    tenant_id,
                    call["id"],
                )
                bodies.append((tenant_id, body))
                answers.append(answer)
            assert await handler.handle(bodies[0][1]) == answers[0]
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM tool_invocations WHERE tenant_id = $1 AND provider_tool_call_id = $2",
                    bodies[0][0],
                    key,
                )
                == 1
            )
            assert (
                await connection.fetchval(
                    "SELECT count(*) FROM tool_invocations WHERE provider_tool_call_id = $1", key
                )
                == 2
            )

    asyncio.run(run())


@pytest.mark.parametrize(
    "bad_arguments",
    [
        {"limit": "5\x00"},
        '{"limit": "5\\u0000"}',  # Vapi may send the arguments as JSON text
        {"limit\x00": "5"},
        {"limit": "5\ud800"},  # half of an emoji: Postgres refuses it like a NUL
    ],
)
def test_text_postgres_cannot_store_does_not_fail_the_batch(bad_arguments, monkeypatch):
    # This test has one connection, and one connection cannot run two transactions side by side.
    monkeypatch.setattr(gateway, "MAX_PARALLEL_TOOL_CALLS", 1)

    async def run():
        async with scenario() as connection:
            tenant_id, call = await tenant_line(connection)
            bad_id, good_id = f"bad-{uuid4()}", f"good-{uuid4()}"
            tool_calls = [
                {"id": bad_id, "function": {"name": "get_call_history", "arguments": bad_arguments}},
                {"id": good_id, "function": {"name": "get_call_history", "arguments": {"limit": 2}}},
            ]
            message = {"type": "tool-calls", "call": call, "toolCallList": tool_calls}

            answer = await handler_for(connection).handle({"message": message})

            assert [result["toolCallId"] for result in answer["results"]] == [bad_id, good_id]
            assert all("result" in result for result in answer["results"])
            rows = await connection.fetch(
                "SELECT provider_tool_call_id, arguments FROM tool_invocations WHERE tenant_id = $1",
                tenant_id,
            )
            stored = {row["provider_tool_call_id"]: row["arguments"] for row in rows}
            assert stored == {bad_id: {"limit": "5"}, good_id: {"limit": 2}}
            inbox_count = await connection.fetchval(
                "SELECT count(*) FROM inbox_events WHERE tenant_id = $1 AND message_type = 'tool-calls'",
                tenant_id,
            )
            assert inbox_count == 2

    asyncio.run(run())


def test_call_report_with_a_nul_character_is_still_saved():
    async def run():
        async with scenario() as connection:
            tenant_id, call = await tenant_line(connection)
            message = {"type": "end-of-call-report", "call": call, "transcript": "AI: Hi\x00 there"}

            assert await handler_for(connection).handle({"message": message}) == {"ok": True}
            transcript = await connection.fetchval(
                "SELECT transcript FROM call_reports WHERE tenant_id = $1", tenant_id
            )
            assert transcript == "AI: Hi there"

    asyncio.run(run())
