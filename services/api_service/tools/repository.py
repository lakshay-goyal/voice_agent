"""
SQL for the tool gateway and the built-in tools (no business logic here).

Every query takes the tenant_id and filters by it. The tenant always comes from
our own calls row (trusted), never from the tool arguments the LLM sends.
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database

# ----------------------------------------------------------------------
# tool_invocations
# ----------------------------------------------------------------------


async def insert_tool_invocation(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    call_id: UUID | None,
    provider_tool_call_id: str,
    tool_name: str,
    arguments: dict,
) -> asyncpg.Record | None:
    """Returns None when this provider_tool_call_id is a duplicate for this tenant."""
    return await connection.fetchrow(
        """
        INSERT INTO tool_invocations (tenant_id, call_id, provider_tool_call_id, tool_name, arguments, status)
        VALUES ($1, $2, $3, $4, $5, 'requested')
        ON CONFLICT (tenant_id, provider_tool_call_id) DO NOTHING
        RETURNING id
        """,
        tenant_id,
        call_id,
        provider_tool_call_id,
        tool_name,
        arguments,
    )


async def mark_tool_succeeded(
    connection: asyncpg.Connection, tenant_id: UUID, invocation_id: UUID, result: dict
) -> bool:
    """
    Returns False when the row is no longer 'requested' (the scheduler's stuck-tool
    sweep already failed it). Then we must not overwrite it or emit a second end event.
    """
    updated_id = await connection.fetchval(
        """
        UPDATE tool_invocations
        SET status = 'succeeded', result = $3, finished_at = now()
        WHERE tenant_id = $1 AND id = $2 AND status = 'requested'
        RETURNING id
        """,
        tenant_id,
        invocation_id,
        result,
    )
    return updated_id is not None


async def mark_tool_failed(
    connection: asyncpg.Connection, tenant_id: UUID, invocation_id: UUID, error_message: str
) -> bool:
    """Same rule as mark_tool_succeeded: only a 'requested' row may be finished."""
    updated_id = await connection.fetchval(
        """
        UPDATE tool_invocations
        SET status = 'failed', error_message = $3, finished_at = now()
        WHERE tenant_id = $1 AND id = $2 AND status = 'requested'
        RETURNING id
        """,
        tenant_id,
        invocation_id,
        error_message,
    )
    return updated_id is not None


async def get_tool_invocation_by_provider_id(
    database: Database, tenant_id: UUID, provider_tool_call_id: str
) -> asyncpg.Record | None:
    return await database.fetchrow(
        "SELECT * FROM tool_invocations WHERE tenant_id = $1 AND provider_tool_call_id = $2",
        tenant_id,
        provider_tool_call_id,
    )


# ----------------------------------------------------------------------
# Authorization facts
# ----------------------------------------------------------------------


async def get_tenant_tool_permission(database: Database, tenant_id: UUID, tool_name: str) -> bool | None:
    """The `allowed` flag, or None when the tenant has no row for this tool."""
    return await database.fetchval(
        "SELECT allowed FROM tenant_tool_permissions WHERE tenant_id = $1 AND tool_name = $2",
        tenant_id,
        tool_name,
    )


async def get_enabled_tools(database: Database, tenant_id: UUID, agent_config_id: UUID | None) -> list | None:
    """
    enabled_tools of the call's agent config; if the call has none, of the tenant's
    default config. None when the tenant has no matching config at all.
    """
    if agent_config_id is not None:
        row = await database.fetchrow(
            "SELECT enabled_tools FROM agent_configs WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            agent_config_id,
        )
        if row is not None:
            return row["enabled_tools"]
    row = await database.fetchrow(
        """
        SELECT enabled_tools FROM agent_configs
        WHERE tenant_id = $1 AND is_default
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        tenant_id,
    )
    return row["enabled_tools"] if row is not None else None


# ----------------------------------------------------------------------
# Data used by the built-in tools
# ----------------------------------------------------------------------


async def get_customer_profile(
    database: Database, tenant_id: UUID, customer_id: UUID
) -> asyncpg.Record | None:
    return await database.fetchrow(
        """
        SELECT full_name, email, notes, created_at
        FROM customers
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        customer_id,
    )


async def list_finalized_calls(
    database: Database, tenant_id: UUID, customer_id: UUID, exclude_call_id: UUID | None, limit: int
) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT id, direction, started_at, duration_seconds, summary
        FROM calls
        WHERE tenant_id = $1
          AND customer_id = $2
          AND status = 'finalized'
          AND ($3::uuid IS NULL OR id <> $3)
        ORDER BY created_at DESC
        LIMIT $4
        """,
        tenant_id,
        customer_id,
        exclude_call_id,
        limit,
    )


async def insert_support_ticket(
    database: Database,
    tenant_id: UUID,
    call_id: UUID | None,
    customer_id: UUID | None,
    tool_invocation_id: UUID | None,
    subject: str,
    description: str,
    priority: str,
) -> asyncpg.Record:
    """
    Idempotent by tool_invocation_id: running the same tool invocation twice
    returns the ticket created the first time instead of a second ticket.
    """
    ticket = await database.fetchrow(
        """
        INSERT INTO support_tickets (tenant_id, call_id, customer_id, tool_invocation_id, subject, description, priority)
        VALUES ($1, $2, $3, $4, $5, $6, $7)
        ON CONFLICT (tool_invocation_id) DO NOTHING
        RETURNING id, priority, status
        """,
        tenant_id,
        call_id,
        customer_id,
        tool_invocation_id,
        subject,
        description,
        priority,
    )
    if ticket is not None:
        return ticket
    return await database.fetchrow(
        "SELECT id, priority, status FROM support_tickets WHERE tenant_id = $1 AND tool_invocation_id = $2",
        tenant_id,
        tool_invocation_id,
    )
