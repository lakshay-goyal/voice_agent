"""
SQL for the `notifications` table (and the tenant's alert e-mail).

Every query is scoped by tenant_id: a notification row always belongs to
the tenant of the event that asked for it.
"""

import asyncpg


async def get_tenant_alert_email(connection: asyncpg.Connection, tenant_id: str) -> str | None:
    """Where this tenant wants operational alerts (None = use the platform support e-mail)."""
    return await connection.fetchval("SELECT alert_email FROM tenants WHERE id = $1", tenant_id)


async def create_pending_notification(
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
    """
    Insert a 'pending' notification and return its id.

    Returns None if a notification for this event already exists
    (source_event_id is UNIQUE), so we never send the same message twice.
    """
    notification_id = await connection.fetchval(
        """
        INSERT INTO notifications
            (tenant_id, source_event_id, source_event_type, call_id, channel, recipient, subject, body,
             template, status)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'pending')
        ON CONFLICT (source_event_id) DO NOTHING
        RETURNING id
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
    return str(notification_id) if notification_id else None


async def mark_notification_sent(
    connection: asyncpg.Connection, tenant_id: str, notification_id: str, attempts: int
) -> None:
    await connection.execute(
        """
        UPDATE notifications
        SET status = 'sent', sent_at = now(), attempts = $3
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        notification_id,
        attempts,
    )


async def mark_notification_failed(
    connection: asyncpg.Connection, tenant_id: str, notification_id: str, attempts: int, error_message: str
) -> None:
    await connection.execute(
        """
        UPDATE notifications
        SET status = 'failed', attempts = $3, error_message = $4
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        notification_id,
        attempts,
        error_message,
    )
