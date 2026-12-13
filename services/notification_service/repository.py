"""SQL for pending → sending → sent/failed/unknown notification delivery.

All writes scope by tenant. The cross-tenant repair scan returns only ids and
owners; its caller rechecks tenant, status and age when updating each row.
"""

import asyncpg

from shared.database.connection import Database


async def get_tenant_alert_email(connection: asyncpg.Connection | Database, tenant_id: str) -> str | None:
    """Where the tenant wants alerts (None means platform support email)."""
    return await connection.fetchval("SELECT alert_email FROM tenants WHERE id = $1", tenant_id)


async def claim_notification_for_sending(
    connection: asyncpg.Connection,
    tenant_id: str,
    source_event_id: str,
    source_event_type: str,
    call_id: str | None,
    channel: str,
    recipient: str,
    subject: str,
    body: str,
    template: str | None,
) -> str | None:
    """Inside the caller's claim transaction, insert then claim only a pending row."""
    await connection.execute(
        """
        INSERT INTO notifications
            (tenant_id, source_event_id, source_event_type, call_id, channel, recipient,
             subject, body, template, status)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'pending')
        ON CONFLICT (source_event_id) DO NOTHING
        """,
        tenant_id,
        source_event_id,
        source_event_type,
        call_id,
        channel,
        recipient,
        subject,
        body,
        template,
    )
    notification_id = await connection.fetchval(
        """UPDATE notifications SET status = 'sending', sending_started_at = now()
        WHERE tenant_id = $1 AND source_event_id = $2 AND status = 'pending' RETURNING id""",
        tenant_id,
        source_event_id,
    )
    return str(notification_id) if notification_id else None


async def get_notification_status(
    connection: asyncpg.Connection, tenant_id: str, source_event_id: str
) -> str | None:
    """Return only the owner's source status; a foreign row appears missing."""
    return await connection.fetchval(
        "SELECT status FROM notifications WHERE tenant_id = $1 AND source_event_id = $2",
        tenant_id,
        source_event_id,
    )


async def mark_notification_sent(
    connection: asyncpg.Connection, tenant_id: str, notification_id: str, attempts: int
) -> bool:
    """Record a known success only while the claim remains sending."""
    changed = await connection.fetchval(
        """UPDATE notifications SET status = 'sent', sent_at = now(), attempts = $3
        WHERE tenant_id = $1 AND id = $2 AND status = 'sending' RETURNING id""",
        tenant_id,
        notification_id,
        attempts,
    )
    return changed is not None


async def mark_notification_failed(
    connection: asyncpg.Connection, tenant_id: str, notification_id: str, attempts: int, error_message: str
) -> bool:
    """Record a known failure without overwriting an unknown result."""
    changed = await connection.fetchval(
        """UPDATE notifications SET status = 'failed', attempts = $3, error_message = $4
        WHERE tenant_id = $1 AND id = $2 AND status = 'sending' RETURNING id""",
        tenant_id,
        notification_id,
        attempts,
        error_message,
    )
    return changed is not None


async def find_stuck_sending_notifications(
    database: Database, timeout_minutes: int, limit: int
) -> list[asyncpg.Record]:
    """Cross-tenant repair scan; writes must recheck these ids with their owners."""
    return await database.fetch(
        """SELECT id, tenant_id FROM notifications
        WHERE status = 'sending' AND sending_started_at < now() - make_interval(mins => $1)
        ORDER BY sending_started_at LIMIT $2""",
        timeout_minutes,
        limit,
    )


async def mark_notification_delivery_unknown(
    connection: asyncpg.Connection,
    tenant_id: str,
    notification_id: str,
    timeout_minutes: int,
    error_message: str,
) -> asyncpg.Record | None:
    """Recheck an expired claim under the write lock before declaring it unknown."""
    return await connection.fetchrow(
        """UPDATE notifications SET status = 'unknown', error_message = $4
        WHERE tenant_id = $1 AND id = $2 AND status = 'sending'
          AND sending_started_at < now() - make_interval(mins => $3)
        RETURNING id, tenant_id, call_id, channel, recipient, source_event_id,
                  source_event_type, status, error_message""",
        tenant_id,
        notification_id,
        timeout_minutes,
        error_message,
    )
