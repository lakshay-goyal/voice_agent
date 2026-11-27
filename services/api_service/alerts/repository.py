"""SQL used by the Alertmanager webhook (only SQL, no decisions)."""

from uuid import UUID

import asyncpg


async def tenant_exists(connection: asyncpg.Connection, tenant_id: UUID) -> bool:
    """True if a tenant with this id exists."""
    found = await connection.fetchval("SELECT 1 FROM tenants WHERE id = $1", tenant_id)
    return found is not None
