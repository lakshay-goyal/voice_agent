"""
SQL for the admin pages: tickets, notifications, usage, dead letters.

Tickets, notifications and usage belong to one tenant and are filtered by
`tenant_id`. Dead letters are platform infrastructure, only the platform
operator sees them (all tenants at once).
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def list_tickets(
    database: Database, tenant_id: UUID, status: str | None, limit: int
) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT * FROM support_tickets
        WHERE tenant_id = $1 AND ($2::text IS NULL OR status = $2)
        ORDER BY created_at DESC
        LIMIT $3
        """,
        tenant_id,
        status,
        limit,
    )


async def list_notifications(
    database: Database, tenant_id: UUID, status: str | None, limit: int
) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT * FROM notifications
        WHERE tenant_id = $1 AND ($2::text IS NULL OR status = $2)
        ORDER BY created_at DESC
        LIMIT $3
        """,
        tenant_id,
        status,
        limit,
    )


async def summarize_usage_by_type(database: Database, tenant_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT usage_type,
               COUNT(*)        AS records,
               SUM(quantity)   AS total_quantity,
               SUM(total_cost) AS total_cost
        FROM usage_records
        WHERE tenant_id = $1
        GROUP BY usage_type
        ORDER BY usage_type
        """,
        tenant_id,
    )


async def list_dead_letters(database: Database, only_open: bool, limit: int) -> list[asyncpg.Record]:
    """Platform-wide on purpose: only the platform operator may call this."""
    return await database.fetch(
        """
        SELECT * FROM dead_letter_events
        WHERE (NOT $1 OR replayed_at IS NULL)
        ORDER BY failed_at DESC
        LIMIT $2
        """,
        only_open,
        limit,
    )


async def get_dead_letter(database: Database, dead_letter_id: int) -> asyncpg.Record | None:
    return await database.fetchrow("SELECT * FROM dead_letter_events WHERE id = $1", dead_letter_id)


async def mark_dead_letter_replayed(connection, dead_letter_id: int) -> asyncpg.Record:
    """`connection` can be the Database or a transaction connection."""
    return await connection.fetchrow(
        "UPDATE dead_letter_events SET replayed_at = now() WHERE id = $1 RETURNING *",
        dead_letter_id,
    )


async def reset_quarantined_outbox_event(connection: asyncpg.Connection, event_id) -> bool:
    """Put a quarantined (poison) outbox row back in the relay's queue. True if a row was reset."""
    result = await connection.execute(
        """
        UPDATE outbox_events
        SET quarantined_at = NULL, attempts = 0, last_attempt_at = NULL, last_error = NULL
        WHERE event_id = $1 AND published_at IS NULL
        """,
        event_id,
    )
    return result != "UPDATE 0"
