"""
SQL for the outbox relay: the `outbox_events` table and its dead letters. SQL only, no logic.

The outbox is platform-wide (rows of every tenant), so these queries are not
tenant-scoped: the relay publishes every tenant's events the same way.
"""

import asyncpg

from shared.database.connection import Database
from shared.events.base_consumer import mask_dead_letter_envelope, mask_dead_letter_value


async def lock_unpublished_batch(
    connection: asyncpg.Connection, batch_size: int, max_retry_delay_seconds: int
) -> list[asyncpg.Record]:
    """Lock up to `batch_size` rows that are due for (another) publish attempt."""
    return await connection.fetch(
        """
        SELECT event_id, event_type, tenant_id, envelope, attempts
        FROM outbox_events
        WHERE published_at IS NULL
          AND quarantined_at IS NULL
          -- back-off: wait 2^attempts seconds (max $2) after a failed attempt
          AND (last_attempt_at IS NULL
               OR last_attempt_at + make_interval(secs => LEAST(power(2, attempts), $2)) <= now())
        ORDER BY created_at
        LIMIT $1
        FOR UPDATE SKIP LOCKED
        """,
        batch_size,
        max_retry_delay_seconds,
    )


async def mark_published(connection: asyncpg.Connection, event_id) -> None:
    await connection.execute(
        "UPDATE outbox_events SET published_at = now() WHERE event_id = $1",
        event_id,
    )


async def record_failed_attempt(connection: asyncpg.Connection, event_id, error_text: str) -> None:
    """Count one failed publish; the row stays in the queue and is retried after the back-off."""
    await connection.execute(
        """
        UPDATE outbox_events
        SET attempts = attempts + 1, last_error = $2, last_attempt_at = now()
        WHERE event_id = $1
        """,
        event_id,
        error_text,
    )


async def quarantine(connection: asyncpg.Connection, event_id, error_text: str) -> None:
    """Count the last failed publish and take the row out of the queue for good."""
    await connection.execute(
        """
        UPDATE outbox_events
        SET attempts = attempts + 1, last_error = $2, last_attempt_at = now(), quarantined_at = now()
        WHERE event_id = $1
        """,
        event_id,
        error_text,
    )


async def insert_dead_letter(
    connection: asyncpg.Connection,
    consumer_name: str,
    event_id,
    event_type: str,
    envelope,
    error_message: str,
    tenant_id,
) -> None:
    """Copy a quarantined row into dead_letter_events with its envelope masked.

    Not shared with BaseEventConsumer._dead_letter on purpose: that INSERT only
    keeps the tenant when it still exists (`SELECT id FROM tenants ...`) and runs
    outside a transaction, while this one copies the outbox row's tenant_id as it is,
    inside the relay's transaction.
    """
    await connection.execute(
        """
        INSERT INTO dead_letter_events (consumer_name, event_id, event_type, envelope, error_message, tenant_id)
        VALUES ($1, $2, $3, $4, $5, $6)
        """,
        consumer_name,
        event_id,
        event_type,
        mask_dead_letter_envelope(envelope)
        if isinstance(envelope, dict)
        else mask_dead_letter_value(envelope),
        error_message,
        tenant_id,
    )


async def count_unpublished(database: Database) -> int:
    return await database.fetchval(
        "SELECT count(*) FROM outbox_events WHERE published_at IS NULL AND quarantined_at IS NULL"
    )


async def count_quarantined(database: Database) -> int:
    return await database.fetchval(
        "SELECT count(*) FROM outbox_events WHERE published_at IS NULL AND quarantined_at IS NOT NULL"
    )


async def delete_published_rows_older_than(database: Database, keep_days: int) -> str:
    """Returns asyncpg's status text, e.g. "DELETE 42"."""
    return await database.execute(
        """
        DELETE FROM outbox_events
        WHERE published_at IS NOT NULL
          AND published_at < now() - make_interval(days => $1)
        """,
        keep_days,
    )
