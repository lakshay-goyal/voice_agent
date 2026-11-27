"""
Deletes old outbox rows that were already published.

Why: once an event is on the event bus, the outbox row is only useful for
debugging. Without cleanup the table would grow forever.
"""

import time

from shared.database.connection import Database
from shared.telemetry import get_logger, get_tracer
from services.outbox_relay.metrics import OUTBOX_ROWS_CLEANED

logger = get_logger(__name__)
tracer = get_tracer(__name__)

CLEANUP_EVERY_SECONDS = 10 * 60   # run about every 10 minutes
KEEP_PUBLISHED_DAYS = 7           # keep published rows for one week


class OutboxCleanup:
    def __init__(self, database: Database):
        self.database = database
        self.last_run_time = 0.0  # 0 -> the first check runs right away

    async def run_if_due(self) -> None:
        """Called on every relay loop, but only does work every ~10 minutes."""
        seconds_since_last_run = time.monotonic() - self.last_run_time
        if seconds_since_last_run < CLEANUP_EVERY_SECONDS:
            return

        self.last_run_time = time.monotonic()
        await self.delete_old_published_rows()

    async def delete_old_published_rows(self) -> None:
        with tracer.start_as_current_span("outbox.cleanup"):
            result = await self.database.execute(
                """
                DELETE FROM outbox_events
                WHERE published_at IS NOT NULL
                  AND published_at < now() - make_interval(days => $1)
                """,
                KEEP_PUBLISHED_DAYS,
            )
            # asyncpg returns a status text like "DELETE 42"
            deleted_count = int(result.split()[-1])
            OUTBOX_ROWS_CLEANED.inc(deleted_count)
            if deleted_count > 0:
                logger.info("deleted old outbox rows", extra={"deleted_count": deleted_count})
