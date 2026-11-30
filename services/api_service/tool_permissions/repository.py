"""SQL for tenant_tool_permissions (always filtered by tenant_id)."""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def list_permissions(database: Database, tenant_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT tool_name, allowed, updated_at
        FROM tenant_tool_permissions
        WHERE tenant_id = $1
        ORDER BY tool_name
        """,
        tenant_id,
    )


async def upsert_permission(
    connection: asyncpg.Connection, tenant_id: UUID, tool_name: str, allowed: bool
) -> None:
    await connection.execute(
        """
        INSERT INTO tenant_tool_permissions (tenant_id, tool_name, allowed, updated_at)
        VALUES ($1, $2, $3, now())
        ON CONFLICT (tenant_id, tool_name)
        DO UPDATE SET allowed = EXCLUDED.allowed, updated_at = now()
        """,
        tenant_id,
        tool_name,
        allowed,
    )
