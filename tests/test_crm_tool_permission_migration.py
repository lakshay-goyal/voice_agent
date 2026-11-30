"""Prove CRM permission migration fail-closed and idempotent; Postgres required, all writes roll back."""

import asyncio
import os
from pathlib import Path
from uuid import UUID, uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncpg
import pytest

from shared.config import get_settings
from shared.database.connection import Database

MIGRATION = Path(__file__).resolve().parents[1] / "db/migrations/021_crm_tool_permission.sql"
ACME = UUID("00000000-0000-0000-0000-000000000001")
GLOBEX = UUID("00000000-0000-0000-0000-000000000002")


async def check_migration(preserve_denial):
    sql = MIGRATION.read_text()  # Missing migration is a red production artifact.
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
                for tenant in [ACME, GLOBEX]:
                    await connection.execute(
                        "INSERT INTO tenants (id, name, slug) VALUES ($1, 'T12 demo', $2) ON CONFLICT (id) DO NOTHING",
                        tenant,
                        "t12-demo-" + tenant.hex,
                    )
                fresh = uuid4()
                await connection.execute(
                    "INSERT INTO tenants (id, name, slug) VALUES ($1, 'T12 fresh', $2)",
                    fresh,
                    "t12-" + fresh.hex,
                )
                await connection.execute(
                    "DELETE FROM tenant_tool_permissions WHERE tenant_id=ANY($1::uuid[]) AND tool_name='lookup_crm_contact'",
                    [ACME, GLOBEX],
                )
                if preserve_denial:
                    await connection.execute(
                        "INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed) VALUES ($1, 'lookup_crm_contact', false)",
                        ACME,
                    )
                await connection.execute(sql)
                if preserve_denial:
                    await connection.execute(sql)
                rows = await connection.fetch(
                    "SELECT tenant_id, allowed FROM tenant_tool_permissions WHERE tenant_id=ANY($1::uuid[]) AND tool_name='lookup_crm_contact'",
                    [ACME, GLOBEX, fresh],
                )
                assert len(rows) == 2
                assert {r["tenant_id"]: r["allowed"] for r in rows} == {
                    ACME: not preserve_denial,
                    GLOBEX: True,
                }
            except asyncpg.LockNotAvailableError:
                pytest.skip("dev database busy")
            finally:
                await transaction.rollback()
    finally:
        await database.close()


def test_tp21_migration_allows_only_demo_tenants():
    asyncio.run(check_migration(False))


def test_tp22_migration_preserves_explicit_denial_on_replay():
    asyncio.run(check_migration(True))
