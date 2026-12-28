"""
Which of an agent's tools may this tenant really use? Asked before an assistant is built.

The tool gateway refuses a forbidden tool anyway (services/api_service/tools/authorization.py).
But an assistant that is OFFERED such a tool promises the caller something it cannot do.
Inbound (api_service) and outbound (call_dispatcher) both need this, and services never
import each other, so the rule and its SQL live here.
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def list_permitted_tool_names(
    connection_or_database: Database | asyncpg.Connection, tenant_id: UUID
) -> set[str]:
    """Only tools with an explicit permission: no row means not allowed."""
    rows = await connection_or_database.fetch(
        "SELECT tool_name FROM tenant_tool_permissions WHERE tenant_id = $1 AND allowed", tenant_id
    )
    return {row["tool_name"] for row in rows}


async def keep_permitted_tools(
    connection_or_database: Database | asyncpg.Connection, tenant_id: UUID, agent_config: dict
) -> dict:
    """
    A copy of the config that offers only permitted tools, in their configured order.
    A database error is passed on: calling with a guessed tool list would be worse than a retry.
    """
    permitted_names = await list_permitted_tool_names(connection_or_database, tenant_id)
    enabled_tools = agent_config.get("enabled_tools") or []
    return {**agent_config, "enabled_tools": [name for name in enabled_tools if name in permitted_names]}
