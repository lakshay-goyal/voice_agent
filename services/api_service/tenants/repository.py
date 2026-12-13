"""SQL for tenants and tenant_api_keys (platform admin only, so no tenant filter on the list)."""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def find_tenant_by_active_api_key(database: Database, key_hash: str) -> asyncpg.Record | None:
    """Resolve a credential before a tenant is known; revoked keys and suspended tenants never match."""
    return await database.fetchrow(
        """
        SELECT k.tenant_id
        FROM tenant_api_keys k
        JOIN tenants t ON t.id = k.tenant_id
        WHERE k.key_hash = $1 AND k.revoked_at IS NULL AND t.status = 'active'
        """,
        key_hash,
    )


async def tenant_exists(database: Database, tenant_id: UUID) -> bool:
    """Check the explicit tenant selected by an already-authenticated platform administrator."""
    return bool(await database.fetchval("SELECT 1 FROM tenants WHERE id = $1", tenant_id))


async def insert_tenant(database: Database, values: dict) -> asyncpg.Record:
    return await database.fetchrow(
        """
        INSERT INTO tenants (slug, name, timezone, calling_hours_start, calling_hours_end,
                             daily_call_quota, max_concurrent_calls, billing_email, alert_email)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        RETURNING *
        """,
        values["slug"],
        values["name"],
        values["timezone"],
        values["calling_hours_start"],
        values["calling_hours_end"],
        values["daily_call_quota"],
        values["max_concurrent_calls"],
        values["billing_email"],
        values["alert_email"],
    )


async def list_tenants(database: Database) -> list[asyncpg.Record]:
    return await database.fetch("SELECT * FROM tenants ORDER BY created_at")


async def get_tenant(database: Database, tenant_id: UUID) -> asyncpg.Record | None:
    return await database.fetchrow("SELECT * FROM tenants WHERE id = $1", tenant_id)


async def insert_api_key(database: Database, tenant_id: UUID, key_hash: str, label: str) -> asyncpg.Record:
    return await database.fetchrow(
        """
        INSERT INTO tenant_api_keys (tenant_id, key_hash, label)
        VALUES ($1, $2, $3)
        RETURNING id, tenant_id, label, created_at
        """,
        tenant_id,
        key_hash,
        label,
    )
