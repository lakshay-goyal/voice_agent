"""
Transactional OUTBOX.

Rule: never publish to Redis directly from business code.
Instead, save the event in the `outbox_events` table INSIDE THE SAME
database transaction as the business change. The outbox-relay service
publishes it afterwards. So either both are saved, or neither is.

    async with database.transaction() as conn:
        await conn.execute("UPDATE calls SET status = 'ended' ...")
        await save_event_to_outbox(conn, event)
"""

import asyncpg

from shared.events.domain_event import DomainEvent
from shared.telemetry.tracing import inject_trace_context


class MissingTenantError(ValueError):
    """Raised when code tries to save an event without a tenant_id (EVENT CONTRACT rule)."""


async def save_event_to_outbox(connection: asyncpg.Connection, event: DomainEvent) -> None:
    # The architecture says EVERY event carries tenant_id. Failing loudly here
    # (inside the transaction) means the business change is rolled back too,
    # so we never store data that no tenant owns.
    if not event.tenant_id:
        raise MissingTenantError(f"event {event.event_type} has no tenant_id")

    if not event.trace_context:
        event.trace_context = inject_trace_context()

    await connection.execute(
        """
        INSERT INTO outbox_events (event_id, event_type, tenant_id, envelope)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (event_id) DO NOTHING
        """,
        event.event_id,
        event.event_type,
        event.tenant_id,
        event.model_dump(mode="json"),
    )
