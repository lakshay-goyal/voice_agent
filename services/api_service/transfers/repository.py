"""
SQL for human transfers (tables from db/migrations/009_transfers.sql).

Only SQL lives here. Every query filters by tenant_id, so one tenant can
never see or change another tenant's destinations or transfers.

`connection` may be the Database or a transaction connection (both have fetch / fetchrow).
"""

from uuid import UUID

import asyncpg

# ----------------------------------------------------------------------
# transfer_destinations
# ----------------------------------------------------------------------


async def get_default_destination(connection, tenant_id: UUID) -> asyncpg.Record | None:
    """The approved number the agent forwards to (one active default per tenant)."""
    return await connection.fetchrow(
        """
        SELECT * FROM transfer_destinations
        WHERE tenant_id = $1 AND active AND is_default
        LIMIT 1
        """,
        tenant_id,
    )


async def list_destinations(connection, tenant_id: UUID) -> list[asyncpg.Record]:
    return await connection.fetch(
        "SELECT * FROM transfer_destinations WHERE tenant_id = $1 ORDER BY is_default DESC, created_at",
        tenant_id,
    )


async def clear_default_destination(connection: asyncpg.Connection, tenant_id: UUID) -> None:
    """Only one default per tenant, so the old default loses its flag first."""
    await connection.execute(
        "UPDATE transfer_destinations SET is_default = false WHERE tenant_id = $1 AND is_default",
        tenant_id,
    )


async def insert_destination(
    connection: asyncpg.Connection, tenant_id: UUID, name: str, phone_number: str, is_default: bool
) -> asyncpg.Record:
    return await connection.fetchrow(
        """
        INSERT INTO transfer_destinations (tenant_id, name, phone_number, is_default)
        VALUES ($1, $2, $3, $4)
        RETURNING *
        """,
        tenant_id,
        name,
        phone_number,
        is_default,
    )


# ----------------------------------------------------------------------
# call_transfers
# ----------------------------------------------------------------------


async def find_transfer_by_tool_call(
    connection, tenant_id: UUID, provider_tool_call_id: str
) -> asyncpg.Record | None:
    return await connection.fetchrow(
        "SELECT * FROM call_transfers WHERE tenant_id = $1 AND provider_tool_call_id = $2",
        tenant_id,
        provider_tool_call_id,
    )


async def find_open_transfer(connection, tenant_id: UUID, call_id: UUID) -> asyncpg.Record | None:
    """The transfer of this call that is still waiting to be forwarded (at most one)."""
    return await connection.fetchrow(
        "SELECT * FROM call_transfers WHERE tenant_id = $1 AND call_id = $2 AND status = 'requested'",
        tenant_id,
        call_id,
    )


async def insert_transfer(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    call_id: UUID,
    destination_id: UUID,
    destination_number: str,
    reason: str | None,
    provider_tool_call_id: str | None,
) -> asyncpg.Record | None:
    """
    Returns None when a unique rule stopped the insert: the same tool call was
    already saved for this tenant, or the call already has an open transfer
    (a parallel request won).
    """
    return await connection.fetchrow(
        """
        INSERT INTO call_transfers
            (tenant_id, call_id, destination_id, destination_number, reason, provider_tool_call_id)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT DO NOTHING
        RETURNING *
        """,
        tenant_id,
        call_id,
        destination_id,
        destination_number,
        reason,
        provider_tool_call_id,
    )


async def complete_open_transfer(
    connection: asyncpg.Connection, tenant_id: UUID, call_id: UUID, new_status: str
) -> asyncpg.Record | None:
    """
    requested -> forwarded / failed. Returns None when there was no open transfer,
    so a repeated "forwarding" webhook does not create a second transfer report.
    """
    return await connection.fetchrow(
        """
        UPDATE call_transfers
        SET status = $3, completed_at = now()
        WHERE tenant_id = $1 AND call_id = $2 AND status = 'requested'
        RETURNING *
        """,
        tenant_id,
        call_id,
        new_status,
    )


async def list_transfers_for_call(connection, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await connection.fetch(
        "SELECT * FROM call_transfers WHERE tenant_id = $1 AND call_id = $2 ORDER BY requested_at",
        tenant_id,
        call_id,
    )


async def call_belongs_to_tenant(connection, tenant_id: UUID, call_id: UUID) -> bool:
    found = await connection.fetchval(
        "SELECT 1 FROM calls WHERE tenant_id = $1 AND id = $2", tenant_id, call_id
    )
    return found is not None


async def find_provider_tool_call_id(connection, tenant_id: UUID, tool_invocation_id: UUID) -> str | None:
    """The provider's tool call id of one of our tool_invocations rows (used as idempotency key)."""
    return await connection.fetchval(
        "SELECT provider_tool_call_id FROM tool_invocations WHERE tenant_id = $1 AND id = $2",
        tenant_id,
        tool_invocation_id,
    )
