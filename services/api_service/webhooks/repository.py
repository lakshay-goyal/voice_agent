"""
SQL used by webhook handling (tenant lookup, finding / creating calls, linking
provider ids, saving end-of-call reports). The call status after 'ringing' is NOT
written here: the call-lifecycle worker owns it (it reacts to our events).

Tenant isolation:
  - The three "resolve" queries at the top have NO tenant filter on purpose:
    they ARE how we find the tenant, using only trusted data (our own calls row,
    or the tenant_phone_numbers mapping).
  - Every other query filters by tenant_id.
"""

from datetime import datetime
from uuid import UUID

import asyncpg

# ----------------------------------------------------------------------
# Tenant resolution (trusted mappings, no tenant known yet)
# ----------------------------------------------------------------------


async def find_call_by_provider_id(connection, provider_call_id: str) -> asyncpg.Record | None:
    """provider_call_id is UNIQUE across all tenants, so this row tells us the tenant."""
    return await connection.fetchrow("SELECT * FROM calls WHERE provider_call_id = $1", provider_call_id)


async def find_call_by_id(connection, call_id: UUID) -> asyncpg.Record | None:
    """Outbound calls: our dispatcher created this row and sent its id as metadata.call_id."""
    return await connection.fetchrow("SELECT * FROM calls WHERE id = $1", call_id)


async def find_tenant_by_phone_number(connection, phone_number: str) -> UUID | None:
    """Inbound calls: the tenant line the customer dialled. Suspended tenants get no calls."""
    return await connection.fetchval(
        """
        SELECT p.tenant_id
        FROM tenant_phone_numbers p
        JOIN tenants t ON t.id = p.tenant_id
        WHERE p.phone_number = $1 AND t.status = 'active'
        """,
        phone_number,
    )


async def find_tenant_by_provider_phone_id(connection, provider_phone_number_id: str) -> UUID | None:
    return await connection.fetchval(
        """
        SELECT p.tenant_id
        FROM tenant_phone_numbers p
        JOIN tenants t ON t.id = p.tenant_id
        WHERE p.provider_phone_number_id = $1 AND t.status = 'active'
        """,
        provider_phone_number_id,
    )


async def find_phone_number_by_provider_id(
    connection, tenant_id: UUID, provider_phone_number_id: str
) -> str | None:
    """The E.164 number of a tenant line when Vapi only sent its phoneNumberId."""
    return await connection.fetchval(
        "SELECT phone_number FROM tenant_phone_numbers WHERE tenant_id = $1 AND provider_phone_number_id = $2",
        tenant_id,
        provider_phone_number_id,
    )


# ----------------------------------------------------------------------
# Calls + customers (always tenant scoped)
# ----------------------------------------------------------------------


async def find_call_in_tenant(connection, tenant_id: UUID, call_id: UUID) -> asyncpg.Record | None:
    return await connection.fetchrow(
        "SELECT * FROM calls WHERE tenant_id = $1 AND id = $2", tenant_id, call_id
    )


async def set_provider_call_id(
    connection: asyncpg.Connection, tenant_id: UUID, call_id: UUID, provider_call_id: str
) -> asyncpg.Record | None:
    """Only fill it when it is still empty (the dispatcher may have stored it already)."""
    await connection.execute(
        """
        UPDATE calls SET provider_call_id = $3, updated_at = now()
        WHERE tenant_id = $1 AND id = $2 AND provider_call_id IS NULL
        """,
        tenant_id,
        call_id,
        provider_call_id,
    )
    return await find_call_in_tenant(connection, tenant_id, call_id)


async def find_customer_by_phone(connection, tenant_id: UUID, phone_number: str) -> asyncpg.Record | None:
    """Two tenants may have a customer with the same phone, so the tenant is part of the match."""
    return await connection.fetchrow(
        "SELECT * FROM customers WHERE tenant_id = $1 AND phone_number = $2", tenant_id, phone_number
    )


async def find_customer_by_id(connection, tenant_id: UUID, customer_id: UUID) -> asyncpg.Record | None:
    return await connection.fetchrow(
        "SELECT * FROM customers WHERE tenant_id = $1 AND id = $2", tenant_id, customer_id
    )


async def insert_call(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    provider_call_id: str,
    direction: str,
    customer_id: UUID | None,
    customer_phone: str | None,
    agent_config_id: UUID | None,
    tenant_phone_number: str | None,
) -> asyncpg.Record | None:
    """Returns None if another request created the same call a moment earlier."""
    return await connection.fetchrow(
        """
        INSERT INTO calls (tenant_id, provider_call_id, direction, customer_id, customer_phone,
                           agent_config_id, tenant_phone_number, status)
        VALUES ($1, $2, $3, $4, $5, $6, $7, 'queued')
        ON CONFLICT (provider_call_id) DO NOTHING
        RETURNING *
        """,
        tenant_id,
        provider_call_id,
        direction,
        customer_id,
        customer_phone,
        agent_config_id,
        tenant_phone_number,
    )


async def mark_call_ringing(connection: asyncpg.Connection, tenant_id: UUID, call_id: UUID) -> None:
    """
    Record the raw provider fact "the phone is ringing" (queued -> ringing only).

    WHY the API writes this one status: the owner's workflow has no event for it and
    nobody reacts to it, but the silent-call timeout (call-dispatcher reconcile_calls)
    restarts its clock on it. Every later status (in_progress, forwarding, ended,
    finalized / failed) is owned by the call-lifecycle worker. Only moving from
    'queued' means this can never undo a status the lifecycle already set.
    """
    await connection.execute(
        "UPDATE calls SET status = 'ringing', updated_at = now() WHERE tenant_id = $1 AND id = $2 AND status = 'queued'",
        tenant_id,
        call_id,
    )


# ----------------------------------------------------------------------
# End-of-call reports (always tenant scoped)
# ----------------------------------------------------------------------


async def insert_inbox_event(
    connection: asyncpg.Connection,
    provider: str,
    provider_event_key: str,
    message_type: str,
    raw_payload: dict,
    tenant_id: UUID | None,
) -> int | None:
    """Persist one webhook; provider identity makes repeated deliveries a no-op."""
    return await connection.fetchval(
        """
        INSERT INTO inbox_events (provider, provider_event_key, message_type, raw_payload, tenant_id)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (provider, provider_event_key) DO NOTHING
        RETURNING id
        """,
        provider,
        provider_event_key,
        message_type,
        raw_payload,
        tenant_id,
    )


async def insert_call_report(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    call_id: UUID,
    ended_reason: str | None,
    started_at: datetime | None,
    ended_at: datetime | None,
    duration_seconds: int | None,
    summary: str | None,
    transcript: str | None,
    recording_url: str | None,
) -> UUID | None:
    """
    Save the final report of a call. Returns the new row id, or None when this call
    already has a report (UNIQUE (tenant_id, call_id)) - then no second event is sent.
    """
    return await connection.fetchval(
        """
        INSERT INTO call_reports (tenant_id, call_id, ended_reason, started_at, ended_at,
                                  duration_seconds, summary, transcript, recording_url)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        ON CONFLICT (tenant_id, call_id) DO NOTHING
        RETURNING id
        """,
        tenant_id,
        call_id,
        ended_reason,
        started_at,
        ended_at,
        duration_seconds,
        summary,
        transcript,
        recording_url,
    )
