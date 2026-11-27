"""
OutboxRelay - the ONLY code that publishes domain events to the event bus.

Business code saves events in the `outbox_events` table (same transaction
as the business change). This worker reads unpublished rows, publishes
them, and marks them as published.

Why `FOR UPDATE SKIP LOCKED`? If we run two relays, each one locks the rows
it is working on and the other relay simply skips them. No double work.

Delivery is "at least once": if we crash after publishing but before marking
the row, the event is published again later. Consumers dedupe by event_id.

Poison rows (see quarantine.py): a row that fails to publish is retried with
back-off; after 10 failures it is QUARANTINED (`quarantined_at` set) and
copied into `dead_letter_events` in the SAME transaction, so an operator can
see it, get alerted and replay it. Quarantined rows are never picked again.
"""

import asyncio

from shared.config import Settings
from shared.database.connection import Database
from shared.events.domain_event import DomainEvent
from shared.events.event_bus import EventBus
from shared.telemetry import extract_trace_context, get_logger, get_tracer
from services.outbox_relay.cleanup import OutboxCleanup
from services.outbox_relay.metrics import (
    OUTBOX_EVENTS_QUARANTINED,
    OUTBOX_EVENTS_RELAYED,
    OUTBOX_QUARANTINED_ROWS,
    OUTBOX_UNPUBLISHED_ROWS,
)
from services.outbox_relay.quarantine import (
    MAX_RETRY_DELAY_SECONDS,
    OUTBOX_RELAY_CONSUMER_NAME,
    build_quarantine_error_message,
    should_quarantine,
)

logger = get_logger(__name__)
tracer = get_tracer(__name__)

BATCH_SIZE = 100


class OutboxRelay:
    def __init__(self, database: Database, event_bus: EventBus, settings: Settings, cleanup: OutboxCleanup):
        self.database = database
        self.event_bus = event_bus
        self.settings = settings
        self.cleanup = cleanup
        self.stop_requested = asyncio.Event()

    async def run_forever(self) -> None:
        logger.info("outbox relay started", extra={"poll_seconds": self.settings.outbox_poll_seconds})
        while not self.stop_requested.is_set():
            found_full_batch = False
            try:
                found_full_batch = await self.relay_one_batch()
                await self.update_lag_metric()
                await self.cleanup.run_if_due()
            except Exception:
                # Never let one bad loop (e.g. DB restart) kill the worker.
                logger.exception("outbox relay loop failed, will try again")

            # A full batch means more rows are probably waiting -> go again right away.
            if not found_full_batch:
                await self.sleep(self.settings.outbox_poll_seconds)

        logger.info("outbox relay stopped")

    def stop(self) -> None:
        self.stop_requested.set()

    async def sleep(self, seconds: float) -> None:
        """Sleep, but wake up immediately when stop() is called."""
        try:
            await asyncio.wait_for(self.stop_requested.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def relay_one_batch(self) -> bool:
        """Publish up to BATCH_SIZE rows. Returns True if the batch was full."""
        # If the event bus is down, every publish would fail and burn one of
        # each row's attempts. Better to wait until the bus is back.
        if not await self.event_bus.is_healthy():
            logger.warning("event bus is not healthy, skipping this relay round")
            return False

        async with self.database.transaction() as connection:
            rows = await connection.fetch(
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
                BATCH_SIZE,
                MAX_RETRY_DELAY_SECONDS,
            )

            for row in rows:
                await self.publish_one_row(connection, row)

        return len(rows) == BATCH_SIZE

    async def publish_one_row(self, connection, row) -> None:
        """Publish one row. On error we remember the error and move on (row is retried later)."""
        event_id = row["event_id"]
        try:
            event = DomainEvent.from_dict(row["envelope"])

            # Continue the trace of the code that created the event.
            parent_context = extract_trace_context(event.trace_context)
            with tracer.start_as_current_span(
                "outbox.publish",
                context=parent_context,
                attributes={"event.id": event.event_id, "event.type": event.event_type},
            ):
                await self.event_bus.publish(event)

            await connection.execute(
                "UPDATE outbox_events SET published_at = now() WHERE event_id = $1",
                event_id,
            )
            OUTBOX_EVENTS_RELAYED.labels(outcome="published").inc()
        except Exception as error:
            OUTBOX_EVENTS_RELAYED.labels(outcome="failed").inc()
            await self.record_failed_attempt(connection, row, error)

    async def record_failed_attempt(self, connection, row, error: Exception) -> None:
        """Count the failure; on the last allowed attempt quarantine the row (same transaction)."""
        event_id = row["event_id"]
        error_text = f"{type(error).__name__}: {error}"[:1000]
        failed_attempts = row["attempts"] + 1

        if not should_quarantine(failed_attempts):
            logger.warning(
                "could not publish outbox event, will retry with back-off",
                extra={"event_id": str(event_id), "attempt": failed_attempts, "error": error_text},
            )
            await connection.execute(
                """
                UPDATE outbox_events
                SET attempts = attempts + 1, last_error = $2, last_attempt_at = now()
                WHERE event_id = $1
                """,
                event_id,
                error_text,
            )
            return

        # Last attempt failed -> quarantine. Both statements run in the
        # relay's transaction, so the row is either quarantined AND visible
        # in dead_letter_events, or neither.
        await connection.execute(
            """
            UPDATE outbox_events
            SET attempts = attempts + 1, last_error = $2, last_attempt_at = now(), quarantined_at = now()
            WHERE event_id = $1
            """,
            event_id,
            error_text,
        )
        await connection.execute(
            """
            INSERT INTO dead_letter_events (consumer_name, event_id, event_type, envelope, error_message, tenant_id)
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            OUTBOX_RELAY_CONSUMER_NAME,
            event_id,
            row["event_type"],
            row["envelope"],
            build_quarantine_error_message(failed_attempts, error_text),
            row["tenant_id"],
        )
        OUTBOX_EVENTS_QUARANTINED.inc()
        # Logged ONCE: the row is never picked up again after this.
        logger.error(
            "outbox event quarantined (poison row), copied to dead_letter_events",
            extra={"event_id": str(event_id), "event_type": row["event_type"], "attempts": failed_attempts},
        )

    async def update_lag_metric(self) -> None:
        unpublished_count = await self.database.fetchval(
            "SELECT count(*) FROM outbox_events WHERE published_at IS NULL AND quarantined_at IS NULL"
        )
        OUTBOX_UNPUBLISHED_ROWS.set(unpublished_count)
        quarantined_count = await self.database.fetchval(
            "SELECT count(*) FROM outbox_events WHERE published_at IS NULL AND quarantined_at IS NOT NULL"
        )
        OUTBOX_QUARANTINED_ROWS.set(quarantined_count)


def create_outbox_relay(database: Database, event_bus: EventBus, settings: Settings) -> OutboxRelay:
    """FACTORY: builds the relay with everything it needs."""
    return OutboxRelay(database, event_bus, settings, cleanup=OutboxCleanup(database))
