"""Prove provider SQL and additive migration with rolled-back PostgreSQL; skips if unavailable."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4
import asyncpg
import pytest
from shared.config import get_settings
from shared.database.connection import Database
from services.api_service.agent_configs import repository
from tests.test_agent_config_service import ACME, GLOBEX

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def provider_connection():
    """Hold schema changes and test rows in one transaction that never commits."""
    database = Database(get_settings().database_url, min_size=1, max_size=1)
    try:
        await asyncio.wait_for(database.connect(), timeout=5)
    except (OSError, asyncio.TimeoutError, asyncpg.PostgresConnectionError):
        pytest.skip("Postgres unavailable")
    try:
        async with database.pool.acquire() as connection:
            transaction = connection.transaction()
            await transaction.start()
            try:
                await connection.execute("SET LOCAL lock_timeout = '3s'")
                yield connection
            except asyncpg.LockNotAvailableError:
                pytest.skip("dev database busy")
            finally:
                await transaction.rollback()
    finally:
        await database.close()


def migration():
    return (ROOT / "db/migrations/018_agent_config_providers.sql").read_text()


def values():
    return {
        "name": "providers-" + str(uuid4()),
        "system_prompt": "Help",
        "first_message": "Hello",
        "llm_model": "model",
        "voice_id": "voice",
        "enabled_tools": [],
        "llm_provider": "anthropic",
        "voice_provider": "11labs",
    }


def test_tp18_migration_defaults_old_configs_preserves_nullable_history_and_is_repeatable():
    async def run():
        async with provider_connection() as connection:
            row = await connection.fetchrow(
                """INSERT INTO agent_configs (tenant_id, name, system_prompt, first_message, voice_id, llm_model, enabled_tools) VALUES ($1, $2, 'Help', 'Hello', 'voice', 'model', '[]'::jsonb) RETURNING *""",
                ACME,
                "old-" + str(uuid4()),
            )
            await connection.execute(
                """INSERT INTO agent_config_versions (tenant_id, agent_config_id, version, name, system_prompt, first_message, voice_id, llm_model, enabled_tools, changed_fields) VALUES ($1, $2, 1, $3, 'Help', 'Hello', 'voice', 'model', '[]'::jsonb, '[]'::jsonb)""",
                ACME,
                row["id"],
                row["name"],
            )
            await connection.execute(migration())
            await connection.execute(migration())
            current = await repository.get_agent_config(connection, ACME, row["id"])
            assert (current["llm_provider"], current["voice_provider"]) == ("openai", "vapi")
            for key, value in row.items():
                assert current[key] == value
            old = (await repository.list_versions(connection, ACME, row["id"]))[0]
            assert old["llm_provider"] is None and old["voice_provider"] is None

    asyncio.run(run())


def test_tp19_insert_persists_providers_in_config_and_snapshot_with_tenant_isolation():
    async def run():
        async with provider_connection() as connection:
            await connection.execute(migration())
            row = await repository.insert_agent_config(connection, ACME, values())
            snapshot = await repository.insert_version_snapshot(connection, row, repository.VERSIONED_FIELDS)
            saved = await repository.get_agent_config(connection, ACME, row["id"])
            for record in [row, snapshot, saved]:
                assert (record["llm_provider"], record["voice_provider"]) == ("anthropic", "11labs")
            assert await repository.get_agent_config(connection, GLOBEX, row["id"]) is None
            assert await repository.list_versions(connection, GLOBEX, row["id"]) == []

    asyncio.run(run())


def test_tp20_update_persists_provider_and_rejects_other_tenant():
    async def run():
        async with provider_connection() as connection:
            await connection.execute(migration())
            row = await repository.insert_agent_config(connection, ACME, values())
            updated = await repository.update_agent_config_content(
                connection, ACME, row["id"], {**row, "voice_provider": "cartesia"}, 2
            )
            assert (updated["llm_provider"], updated["voice_provider"], updated["version"]) == (
                "anthropic",
                "cartesia",
                2,
            )
            denied = await repository.update_agent_config_content(
                connection, GLOBEX, row["id"], {**row, "voice_provider": "openai"}, 3
            )
            assert denied is None
            assert dict(await repository.get_agent_config(connection, ACME, row["id"])) == dict(updated)

    asyncio.run(run())
