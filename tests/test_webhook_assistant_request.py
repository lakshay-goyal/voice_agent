"""Prove config-first inbound, retries and tenant isolation in rolled-back Postgres transactions.

Needs local Postgres with migrations through 015; skips only when unavailable.
All writes stay in an outer transaction, invisible to outbox relay and consumers.
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.api_service.tools.authorization import ToolAuthorizer  # noqa: E402
from services.api_service.webhooks.handlers import VapiWebhookHandler  # noqa: E402
from services.api_service.webhooks.tenant_resolver import UnknownTenantError  # noqa: E402
from shared.config import get_settings  # noqa: E402
from shared.database.connection import Database  # noqa: E402


class SavepointDatabase:
    """Run handler transactions as savepoints inside the test's rolled-back transaction."""

    def __init__(self, connection):
        self.connection = connection

    @asynccontextmanager
    async def transaction(self):
        async with self.connection.transaction():
            yield self.connection

    async def fetch(self, query, *args):
        return await self.connection.fetch(query, *args)

    async def fetchrow(self, query, *args):
        return await self.connection.fetchrow(query, *args)

    async def fetchval(self, query, *args):
        return await self.connection.fetchval(query, *args)

    async def execute(self, query, *args):
        return await self.connection.execute(query, *args)


class FakeConfigCache:
    """Serve tenant-owned configs and inject an interleaved winner or a read failure."""

    def __init__(self):
        self.defaults = {}
        self.configs = {}
        self.default_error = None
        self.config_error = None
        self.on_read = None

    async def get_default_config(self, tenant_id):
        if self.default_error:
            raise self.default_error
        config = self.defaults.get(tenant_id)
        if self.on_read:
            callback, self.on_read = self.on_read, None
            await callback()
        return config

    async def get_config(self, tenant_id, config_id):
        if self.config_error:
            raise self.config_error
        return self.configs.get((tenant_id, config_id))


class Scenario:
    """Keep each scenario's isolated tenant, line, configs and observable stored results."""

    def __init__(self, database):
        self.db = database
        self.cache = FakeConfigCache()
        self.provider_id = f"t01-{uuid4()}"

    async def add_tenant(self):
        tenant = uuid4()
        line = "+1999" + str(uuid4().int % 10_000_000).zfill(7)
        await self.db.execute(
            "INSERT INTO tenants (id, slug, name) VALUES ($1, $2, 'T01')", tenant, f"t01-{tenant}"
        )
        await self.db.execute(
            "INSERT INTO tenant_phone_numbers (tenant_id, phone_number, provider_phone_number_id) VALUES ($1, $2, $3)",
            tenant,
            line,
            f"t01-line-{uuid4()}",
        )
        configs = []
        for name, default, tools in (
            ("A", True, ["get_call_history", "search_knowledge_base"]),
            ("B", False, ["get_call_history"]),
        ):
            config = dict(
                await self.db.fetchrow(
                    """INSERT INTO agent_configs (tenant_id, name, system_prompt, first_message, voice_id,
                                              llm_model, enabled_tools, is_default)
                   VALUES ($1, $2, 'Help', 'Hello', 'jennifer', 'gpt-4o-mini', $3, $4) RETURNING *""",
                    tenant,
                    name,
                    tools,
                    default,
                )
            )
            configs.append(config)
            self.cache.configs[(tenant, config["id"])] = config
        await self.db.execute(
            """INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed)
               VALUES ($1, 'get_call_history', true), ($1, 'search_knowledge_base', true)""",
            tenant,
        )
        self.cache.defaults[tenant] = configs[1]
        return tenant, line, *configs

    def body(self, message_type="assistant-request", line=None):
        return {
            "message": {
                "type": message_type,
                "status": "ringing",
                "call": {
                    "id": self.provider_id,
                    "type": "inboundPhoneCall",
                    "phoneNumber": {"number": line or self.line},
                    "customer": {"number": "+15551234567"},
                },
            }
        }

    def handler(self, cache=True):
        return VapiWebhookHandler(self.db, get_settings(), None, self.cache if cache else None)

    async def row(self):
        return await self.db.fetchrow("SELECT * FROM calls WHERE provider_call_id = $1", self.provider_id)

    async def counts(self):
        return (
            await self.db.fetchval(
                "SELECT count(*) FROM calls WHERE provider_call_id = $1", self.provider_id
            ),
            await self.db.fetchval(
                "SELECT count(*) FROM inbox_events WHERE raw_payload->'message'->'call'->>'id' = $1",
                self.provider_id,
            ),
            await self.db.fetchval(
                "SELECT count(*) FROM outbox_events WHERE event_type = 'call.received' AND envelope->'payload'->>'provider_call_id' = $1",
                self.provider_id,
            ),
        )

    async def winner(self, config_id):
        return await self.db.fetchrow(
            """INSERT INTO calls (tenant_id, provider_call_id, direction, status, agent_config_id)
               VALUES ($1, $2, 'inbound', 'ringing', $3) ON CONFLICT DO NOTHING RETURNING *""",
            self.tenant,
            self.provider_id,
            config_id,
        )


@asynccontextmanager
async def scenario():
    database = Database(get_settings().database_url, min_size=1, max_size=1)
    try:
        await asyncio.wait_for(database.connect(), timeout=4)
    except (OSError, asyncpg.PostgresError, TimeoutError):
        pytest.skip("Postgres is unavailable")
    try:
        async with database.pool.acquire() as connection:
            if not await connection.fetchval("SELECT to_regclass('public.call_reports')"):
                pytest.skip("Postgres requires migration 015")
            transaction = connection.transaction()
            await transaction.start()
            try:
                case = Scenario(SavepointDatabase(connection))
                case.tenant, case.line, case.a, case.b = await case.add_tenant()
                yield case
            finally:
                await transaction.rollback()
    finally:
        await database.close()


def test_tp08_cached_config_is_stored_and_matches_tool_authorization():
    async def run():
        async with scenario() as s:
            result = await s.handler().handle(s.body())
            row = await s.row()
            assert result["assistant"]["name"] == s.b["name"]
            assert [tool["function"]["name"] for tool in result["assistant"]["model"]["tools"]] == [
                "get_call_history"
            ]
            assert row["agent_config_id"] == s.b["id"]
            authorizer = ToolAuthorizer(s.db)
            denied = await authorizer.authorize(s.tenant, row["agent_config_id"], "search_knowledge_base")
            assert not denied.allowed and denied.reason == "not_enabled_for_agent"
            assert (await authorizer.authorize(s.tenant, row["agent_config_id"], "get_call_history")).allowed

    asyncio.run(run())


def test_tp09_negative_cache_stores_null_and_answers_fallback():
    async def run():
        async with scenario() as s:
            s.cache.defaults[s.tenant] = None
            result = await s.handler().handle(s.body())
            assert result["assistant"]["name"] == "Default Support Agent"
            assert (await s.row())["agent_config_id"] is None

    asyncio.run(run())


def test_tp10_duplicate_keeps_stored_config_after_default_changes():
    async def run():
        async with scenario() as s:
            handler = s.handler()
            await handler.handle(s.body())
            s.cache.defaults[s.tenant] = s.a
            result = await handler.handle(s.body())
            assert result["assistant"]["name"] == s.b["name"]
            assert (await s.row())["agent_config_id"] == s.b["id"]
            assert await s.counts() == (1, 1, 1)

    asyncio.run(run())


def test_tp11_insert_loser_answers_winners_config():
    async def run():
        async with scenario() as s:

            async def insert_winner():
                await s.winner(s.a["id"])

            s.cache.on_read = insert_winner
            result = await s.handler().handle(s.body())
            assert result["assistant"]["name"] == s.a["name"]
            assert (await s.row())["agent_config_id"] == s.a["id"]
            assert await s.counts() == (1, 1, 0)

    asyncio.run(run())


def test_tp12_insert_loser_with_null_winner_reloads_default_chain():
    async def run():
        async with scenario() as s:

            async def insert_winner():
                await s.winner(None)
                s.cache.defaults[s.tenant] = s.a

            s.cache.on_read = insert_winner
            result = await s.handler().handle(s.body())
            assert result["assistant"]["name"] == s.a["name"]
            assert (await s.row())["agent_config_id"] is None
            assert await s.counts() == (1, 1, 0)

    asyncio.run(run())


def test_tp13_unknown_line_reads_no_config_and_writes_nothing():
    async def run():
        async with scenario() as s:
            s.cache.default_error = AssertionError("untrusted config read")
            s.cache.config_error = AssertionError("untrusted config read")
            with pytest.raises(UnknownTenantError):
                await s.handler().handle(s.body(line="+1999000000000000"))
            assert await s.counts() == (0, 0, 0)

    asyncio.run(run())


def test_tp14_default_failure_leaves_no_inbox_call_or_event():
    async def run():
        async with scenario() as s:
            s.cache.default_error = RuntimeError("default unavailable")
            with pytest.raises(RuntimeError, match="default unavailable"):
                await s.handler().handle(s.body())
            assert await s.counts() == (0, 0, 0)

    asyncio.run(run())


def test_tp15_existing_config_failure_leaves_inbox_and_events_unchanged():
    async def run():
        async with scenario() as s:
            await s.winner(s.b["id"])
            s.cache.config_error = RuntimeError("config unavailable")
            with pytest.raises(RuntimeError, match="config unavailable"):
                await s.handler().handle(s.body())
            assert await s.counts() == (1, 0, 0)

    asyncio.run(run())


def test_tp16_post_commit_read_failure_retry_uses_stored_config_once():
    async def run():
        async with scenario() as s:

            async def insert_winner():
                await s.winner(s.a["id"])

            s.cache.on_read = insert_winner
            s.cache.config_error = RuntimeError("config unavailable")
            handler = s.handler()
            with pytest.raises(RuntimeError, match="config unavailable"):
                await handler.handle(s.body())
            assert await s.counts() == (1, 1, 0)
            s.cache.config_error = None
            s.cache.defaults[s.tenant] = s.b
            result = await handler.handle(s.body())
            assert result["assistant"]["name"] == s.a["name"]
            assert (await s.row())["agent_config_id"] == s.a["id"]
            assert await s.counts() == (1, 1, 0)

    asyncio.run(run())


def test_tp17_without_cache_stores_and_answers_database_default():
    async def run():
        async with scenario() as s:
            result = await s.handler(cache=False).handle(s.body())
            assert result["assistant"]["name"] == s.a["name"]
            assert (await s.row())["agent_config_id"] == s.a["id"]

    asyncio.run(run())


def test_tp18_status_update_keeps_database_default_selection():
    async def run():
        async with scenario() as s:
            assert await s.handler().handle(s.body("status-update")) == {"ok": True}
            assert (await s.row())["agent_config_id"] == s.a["id"]

    asyncio.run(run())


async def foreign_config_scenario(s, *, cache):
    other, line, default, _ = await s.add_tenant()
    s.tenant, s.line = other, line
    s.cache.defaults[other] = default
    await s.winner(s.b["id"])
    result = await s.handler(cache=cache).handle(s.body())
    assert result["assistant"]["name"] == default["name"]
    assert result["assistant"]["name"] != s.b["name"]
    assert (await s.row())["agent_config_id"] == s.b["id"]


def test_tp19_foreign_stored_config_warns_and_uses_tenant_default(caplog):
    async def run():
        async with scenario() as s:
            with caplog.at_level(logging.WARNING):
                await foreign_config_scenario(s, cache=True)
            records = [r for r in caplog.records if getattr(r, "agent_config_id", None) == str(s.b["id"])]
            assert len(records) == 1
            assert records[0].tenant_id == str(s.tenant)

    asyncio.run(run())


def test_tp20_both_tenant_lines_store_their_own_cached_configs():
    async def run():
        async with scenario() as s:
            other, other_line, _, other_config = await s.add_tenant()
            for tenant, line, config in ((s.tenant, s.line, s.b), (other, other_line, other_config)):
                s.provider_id = f"t01-{uuid4()}"
                result = await s.handler().handle(s.body(line=line))
                row = await s.row()
                assert row["tenant_id"] == tenant
                assert row["agent_config_id"] == config["id"]
                assert result["assistant"]["name"] == config["name"]
                assert (
                    await s.db.fetchval(
                        "SELECT tenant_id FROM agent_configs WHERE id = $1", row["agent_config_id"]
                    )
                    == tenant
                )

    asyncio.run(run())


def test_tp21_new_inbound_emits_exactly_one_received_event():
    async def run():
        async with scenario() as s:
            await s.handler().handle(s.body())
            assert await s.counts() == (1, 1, 1)

    asyncio.run(run())


def test_tp22_uncached_existing_call_answers_stored_nondefault():
    async def run():
        async with scenario() as s:
            await s.winner(s.b["id"])
            result = await s.handler(cache=False).handle(s.body())
            assert result["assistant"]["name"] == s.b["name"]
            assert (await s.row())["agent_config_id"] == s.b["id"]

    asyncio.run(run())


def test_tp23_fallback_preload_loses_to_stored_config():
    async def run():
        async with scenario() as s:
            s.cache.defaults[s.tenant] = None

            async def insert_winner():
                await s.winner(s.b["id"])

            s.cache.on_read = insert_winner
            result = await s.handler().handle(s.body())
            assert result["assistant"]["name"] == s.b["name"]
            assert (await s.row())["agent_config_id"] == s.b["id"]
            assert await s.counts() == (1, 1, 0)

    asyncio.run(run())


def test_tp24_uncached_foreign_stored_config_uses_scoped_default(caplog):
    async def run():
        async with scenario() as s:
            with caplog.at_level(logging.WARNING):
                await foreign_config_scenario(s, cache=False)
            records = [r for r in caplog.records if getattr(r, "agent_config_id", None) == str(s.b["id"])]
            assert len(records) == 1

    asyncio.run(run())
