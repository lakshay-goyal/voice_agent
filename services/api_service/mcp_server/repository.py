"""SQL for the MCP server."""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def find_call(database: Database, tenant_id: UUID, call_id: UUID) -> asyncpg.Record | None:
    """The columns the tool gateway needs. Another tenant's call id looks like an unknown one."""
    return await database.fetchrow(
        "SELECT id, tenant_id, customer_id, agent_config_id, status FROM calls WHERE tenant_id = $1 AND id = $2",
        tenant_id,
        call_id,
    )
