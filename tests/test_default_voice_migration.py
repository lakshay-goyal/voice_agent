"""Prove migration 024 replaces only the voice Vapi rejects; Postgres required, all writes roll back."""

import asyncio
import os
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncpg
import pytest

from shared.config import get_settings
from shared.database.connection import Database

MIGRATION = Path(__file__).resolve().parents[1] / "db/migrations/024_default_voice.sql"


async def voices_after_migration() -> dict[str, str]:
    """Insert configs with several voices, run the migration twice, return the voice of each config."""
    sql = MIGRATION.read_text()
    database = Database(get_settings().database_url, min_size=1, max_size=1)
    try:
        await database.connect()
    except (OSError, asyncpg.PostgresError) as error:
        pytest.skip(f"Postgres unavailable: {type(error).__name__}")
    try:
        async with database.pool.acquire() as connection:
            transaction = connection.transaction()
            await transaction.start()
            try:
                await connection.execute("SET LOCAL lock_timeout = '3s'")
                tenant_id = uuid4()
                await connection.execute(
                    "INSERT INTO tenants (id, slug, name) VALUES ($1, $2, 'Voices')",
                    tenant_id,
                    f"voice-{tenant_id}",
                )
                for name, provider, voice_id in (
                    ("vapi jennifer", "vapi", "jennifer"),
                    ("playht jennifer", "playht", "jennifer"),
                    ("chosen voice", "vapi", "Clara"),
                ):
                    config_id = await connection.fetchval(
                        """INSERT INTO agent_configs (tenant_id, name, system_prompt, first_message,
                                                      voice_provider, voice_id)
                           VALUES ($1, $2, 'Help', 'Hello', $3, $4) RETURNING id""",
                        tenant_id,
                        name,
                        provider,
                        voice_id,
                    )
                    await connection.execute(
                        """INSERT INTO agent_config_versions (tenant_id, agent_config_id, version, name, system_prompt,
                                                              first_message, voice_id, llm_model)
                           VALUES ($1, $2, 1, $3, 'Help', 'Hello', $4, 'gpt-4o-mini')""",
                        tenant_id,
                        config_id,
                        name,
                        voice_id,
                    )
                await connection.execute(sql)
                await connection.execute(sql)
                await connection.execute(
                    """INSERT INTO agent_configs (tenant_id, name, system_prompt, first_message)
                       VALUES ($1, 'no voice given', 'Help', 'Hello')""",
                    tenant_id,
                )
                rows = await connection.fetch(
                    "SELECT name, voice_id FROM agent_configs WHERE tenant_id = $1", tenant_id
                )
                history = await connection.fetchval(
                    """SELECT voice_id FROM agent_config_versions
                       WHERE tenant_id = $1 AND name = 'vapi jennifer'""",
                    tenant_id,
                )
                return {**{row["name"]: row["voice_id"] for row in rows}, "history": history}
            except asyncpg.LockNotAvailableError:
                pytest.skip("dev database busy")
            finally:
                await transaction.rollback()
    finally:
        await database.close()


def test_only_the_voice_vapi_rejects_is_replaced():
    assert asyncio.run(voices_after_migration()) == {
        "vapi jennifer": "Elliot",
        "playht jennifer": "jennifer",  # a real PlayHT voice
        "chosen voice": "Clara",
        "no voice given": "Elliot",
        "history": "jennifer",  # versions record what was really used, so they stay as they were
    }
