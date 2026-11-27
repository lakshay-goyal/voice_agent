"""SQL for the business audit ledger (`audit_log`). Only SQL lives here, no decisions."""

import asyncpg

from shared.events import DomainEvent
from shared.security.redaction import mask_pii


async def insert_audit_entry(connection: asyncpg.Connection, event: DomainEvent) -> bool:
    """
    Store one event in audit_log with secrets removed and personal data masked.

    The row carries the event's tenant_id, so a tenant only ever sees its own
    audit trail and the retention job can delete per tenant.
    Returns False if the event was already stored (event_id is UNIQUE).
    """
    inserted_id = await connection.fetchval(
        """
        INSERT INTO audit_log
            (event_id, tenant_id, event_type, call_id, correlation_id, source_service, payload, occurred_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        ON CONFLICT (event_id) DO NOTHING
        RETURNING id
        """,
        event.event_id,
        event.tenant_id,
        event.event_type,
        event.call_id,
        event.correlation_id,
        event.source_service,
        mask_pii(event.payload),
        event.occurred_at,
    )
    return inserted_id is not None
