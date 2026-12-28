"""SQL for inbound customer e-mail. Scoped by tenant, or by the trusted mailbox mapping."""

from datetime import datetime
from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def find_tenant_for_mailbox(connection: asyncpg.Connection, mailbox_address: str) -> UUID | None:
    """
    The tenant that owns this support mailbox. This is our TRUSTED mapping: the webhook
    only names an address, and only an address we registered maps to a tenant.
    """
    return await connection.fetchval(
        """
        SELECT tenant_id
        FROM tenant_integrations
        WHERE provider = 'email' AND external_account_id = $1
        """,
        mailbox_address,
    )


async def find_customer_ids_by_email(
    connection: asyncpg.Connection, tenant_id: UUID, email_address: str
) -> list[UUID]:
    """At most two ids: the service only needs to know "none", "exactly one" or "several"."""
    rows = await connection.fetch(
        "SELECT id FROM customers WHERE tenant_id = $1 AND lower(trim(email)) = $2 LIMIT 2",
        tenant_id,
        email_address,
    )
    return [row["id"] for row in rows]


async def insert_received_email(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    customer_id: UUID | None,
    provider_event_id: str,
    from_email: str,
    subject: str,
    body_text: str,
    received_at: datetime,
) -> UUID | None:
    """Returns the new id, or None when this tenant already has this e-mail."""
    return await connection.fetchval(
        """
        INSERT INTO customer_emails (tenant_id, customer_id, provider_event_id, from_email,
                                     subject, body_text, received_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7)
        ON CONFLICT (tenant_id, provider_event_id) DO NOTHING
        RETURNING id
        """,
        tenant_id,
        customer_id,
        provider_event_id,
        from_email,
        subject,
        body_text,
        received_at,
    )


async def list_received_emails(
    database: Database, tenant_id: UUID, customer_id: UUID, limit: int
) -> list[asyncpg.Record]:
    """Newest first. E-mails from unrecognised senders have no customer, so they are never listed here."""
    return await database.fetch(
        """
        SELECT subject, body_text, received_at
        FROM customer_emails
        WHERE tenant_id = $1 AND customer_id = $2
        ORDER BY received_at DESC, id
        LIMIT $3
        """,
        tenant_id,
        customer_id,
        limit,
    )
