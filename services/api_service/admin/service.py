"""Build admin views and safely replay failed events."""

from uuid import UUID

from pydantic import ValidationError

from services.api_service.admin import repository
from services.api_service.admin.usage_summary import build_usage_summary_response
from shared.database.connection import Database
from shared.events import DomainEvent, EventBus
from shared.telemetry import get_logger

logger = get_logger(__name__)

# Dead letters written by the outbox relay are poison OUTBOX rows (never published),
# not events a consumer failed to handle.
OUTBOX_RELAY_CONSUMER = "outbox-relay"


class DeadLetterNotFoundError(Exception):
    """The requested dead letter no longer exists."""


class InvalidDeadLetterEnvelopeError(Exception):
    """The stored envelope is not a valid DomainEvent, so replaying it would only fail again."""


class OutboxRowMissingError(Exception):
    """The quarantined outbox row is gone (or already published), so there is nothing to reset."""


async def replay_dead_letter(database: Database, event_bus: EventBus, dead_letter_id: int) -> dict:
    """
    Try a failed event again.

    - Poison outbox row (consumer 'outbox-relay'): reset the outbox row so the
      relay publishes it again. Reset + "replayed" mark happen in ONE transaction.
      We do not publish ourselves: the outbox relay stays the only publisher.
    - Consumer failure: put the event back on the event bus. Consumers are
      idempotent (processed_events table), so one that already handled it skips it.
    """
    dead_letter = await repository.get_dead_letter(database, dead_letter_id)
    if dead_letter is None:
        raise DeadLetterNotFoundError(dead_letter_id)

    try:
        event = DomainEvent.from_dict(dead_letter["envelope"])
    except (ValidationError, TypeError, ValueError) as error:
        raise InvalidDeadLetterEnvelopeError(str(error)) from error

    stream_message_id = None
    if dead_letter["consumer_name"] == OUTBOX_RELAY_CONSUMER:
        async with database.transaction() as connection:
            was_reset = await repository.reset_quarantined_outbox_event(connection, dead_letter["event_id"])
            if not was_reset:
                raise OutboxRowMissingError(dead_letter_id)
            updated = await repository.mark_dead_letter_replayed(connection, dead_letter_id)
        replay_method = "outbox_reset"
    else:
        stream_message_id = await event_bus.publish(event)
        updated = await repository.mark_dead_letter_replayed(database, dead_letter_id)
        replay_method = "republished"

    logger.info(
        "Dead letter replayed",
        extra={
            "dead_letter_id": dead_letter_id,
            "event_id": event.event_id,
            "event_type": event.event_type,
            "replay_method": replay_method,
        },
    )
    return {
        "dead_letter_id": dead_letter_id,
        "event_id": event.event_id,
        "event_type": event.event_type,
        "replay_method": replay_method,
        "stream_message_id": stream_message_id,
        "replayed_at": updated["replayed_at"],
    }


async def list_tickets(database: Database, tenant_id: UUID, status: str | None, limit: int) -> list[dict]:
    rows = await repository.list_tickets(database, tenant_id, status, limit)
    return [dict(row) for row in rows]


async def list_notifications(
    database: Database, tenant_id: UUID, status: str | None, limit: int
) -> list[dict]:
    rows = await repository.list_notifications(database, tenant_id, status, limit)
    return [dict(row) for row in rows]


async def usage_summary(database: Database, tenant_id: UUID) -> dict:
    rows = await repository.summarize_usage_by_type(database, tenant_id)
    return build_usage_summary_response(tenant_id, rows)


async def list_dead_letters(database: Database, only_open: bool, limit: int) -> list[dict]:
    rows = await repository.list_dead_letters(database, only_open, limit)
    return [dict(row) for row in rows]
