"""
BaseEventConsumer - the parent class of every event consumer service.

A child class only has to say:
    1. its name                      -> consumer_name = "audit-writer"
    2. which events it wants         -> interested_event_types = {...}  (empty set = ALL events)
    3. what to do with one event     -> async def handle_event(self, event, connection)
    4. optional network preparation -> prepare(event), then handle_prepared(event, connection, result)

This class takes care of the hard "production" parts:
    - reading from the Redis stream with a consumer group
    - IDEMPOTENCY: the `processed_events` row and the business change are
      committed in ONE transaction, so an event is never handled twice
    - NON-BLOCKING retries: a failed event stays pending and is re-delivered
      later with back-off, while new events keep flowing; after
      1 + consumer_max_retries deliveries it goes to the DEAD-LETTER (table + stream)
    - re-claiming messages a crashed worker never acknowledged
    - DATABASE OUTAGES: while the database is down we read and retry nothing, so a
      healthy event does not use up its deliveries on an outage
    - a LOST consumer group (Redis restarted empty, stream deleted) is created again
    - tracing (continues the producer's trace) + metrics

The retry decisions themselves are pure functions in
shared/events/retry_policy.py (unit tested without Redis).
"""

import asyncio
import json
import re
import socket
import time
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import asyncpg
from opentelemetry.trace import SpanKind, Status, StatusCode
from redis.exceptions import ResponseError

from shared.config import Settings
from shared.database.connection import Database
from shared.events.domain_event import DomainEvent
from shared.events.event_bus import EventBus, ReceivedMessage
from shared.events.retry_policy import (
    ACTION_DEAD_LETTER,
    ACTION_RETRY,
    PendingMessage,
    decide_pending_action,
    required_idle_seconds,
)
from shared.security.redaction import _is_pii_key, _is_secret_key, mask_name, mask_pii_text
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.metrics import EVENT_END_TO_END_SECONDS, EVENT_PROCESSING_SECONDS, EVENTS_CONSUMED
from shared.telemetry.tracing import extract_trace_context, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)


UUID_PATTERN = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
DEAD_LETTER_HEADER_FIELDS = frozenset(
    {
        "event_id",
        "event_type",
        "schema_version",
        "occurred_at",
        "source_service",
        "tenant_id",
        "call_id",
        "tool_invocation_id",
        "correlation_id",
        "causation_id",
        "trace_context",
    }
)


def mask_dead_letter_value(value: Any) -> Any:
    """Mask PII recursively while keeping UUID substrings usable for replay."""
    if isinstance(value, dict):
        masked = {}
        for key, item in value.items():
            if _is_secret_key(str(key)):
                masked[key] = "***"
            elif _is_pii_key(str(key)) and isinstance(item, str):
                masked[key] = mask_name(item)
            else:
                masked[key] = mask_dead_letter_value(item)
        return masked
    if isinstance(value, list):
        return [mask_dead_letter_value(item) for item in value]
    if isinstance(value, str):
        # The card-number pattern also matches digits across UUID hyphens.
        # Mask only the text between UUIDs so replay ids remain unchanged.
        parts = []
        previous_end = 0
        for match in UUID_PATTERN.finditer(value):
            parts.append(mask_pii_text(value[previous_end : match.start()]))
            parts.append(match.group())
            previous_end = match.end()
        parts.append(mask_pii_text(value[previous_end:]))
        return "".join(parts)
    return value


def mask_dead_letter_envelope(envelope: dict) -> dict:
    """Keep event headers raw and mask every other key using its PII/secret rule."""
    headers = {key: value for key, value in envelope.items() if key in DEAD_LETTER_HEADER_FIELDS}
    body = {key: value for key, value in envelope.items() if key not in DEAD_LETTER_HEADER_FIELDS}
    return headers | mask_dead_letter_value(body)


def known_tenant_uuid(event: DomainEvent | None) -> UUID | None:
    """
    The event's tenant as a UUID, or None if it is missing / not a valid UUID.
    (The SQL above also turns an unknown tenant into NULL, so a broken event can
    still be recorded instead of failing on the foreign key.)
    """
    if event is None or not event.tenant_id:
        return None
    try:
        return UUID(str(event.tenant_id))
    except ValueError:
        return None


def is_missing_group_error(error: Exception) -> bool:
    """Redis answers "NOGROUP ..." when the stream or our consumer group does not exist (any more)."""
    return isinstance(error, ResponseError) and str(error).startswith("NOGROUP")


class BaseEventConsumer(ABC):
    """Handle event delivery, transactions, retries, and dead letters for workers."""

    consumer_name: str = "base-consumer"
    interested_event_types: set[str] = set()  # empty = every event
    # How often we look at the pending list for messages to retry / dead-letter.
    reclaim_interval_seconds: float = 2.0
    # How long one read waits for new messages (also how quickly the reclaim step can run).
    read_block_ms: int = 2000
    # How many pending entries one reclaim step looks at (oldest first).
    pending_batch_size: int = 100
    # Pause after a loop error, and between two looks at a database that is down.
    error_pause_seconds: float = 2.0

    def __init__(self, database: Database, event_bus: EventBus, settings: Settings):
        self.database = database
        self.event_bus = event_bus
        self.settings = settings
        self.worker_name = f"{self.consumer_name}-{socket.gethostname()}"
        self._running = True
        # message_id -> the last error we saw for it, so the dead letter says WHY it failed.
        # Only a helpful hint: after a restart (or on another worker) it is simply missing.
        self._last_error_by_message_id: dict[str, str] = {}

    # ------------------------------------------------------------------
    # The ONE method children must write
    # ------------------------------------------------------------------
    @abstractmethod
    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """Do the work. Use `connection` for every DB write (it is inside the transaction)."""

    async def prepare(self, event: DomainEvent) -> Any:
        """Prepare idempotently before the claim, without a transaction or row lock.

        Overrides may do network I/O and must pass provider timeouts. A losing
        claim discards the result; rollback can cause preparation to run again.
        """
        return None

    async def handle_prepared(
        self, event: DomainEvent, connection: asyncpg.Connection, prepared: Any
    ) -> None:
        """Apply the prepared result inside the claimed transaction; default to the old hook."""
        await self.handle_event(event, connection)

    def _prepare_is_overridden(self) -> bool:
        """Avoid an extra pool query for consumers using only the legacy hook."""
        return type(self).prepare is not BaseEventConsumer.prepare

    async def _already_processed(self, event: DomainEvent) -> bool:
        """Check committed work without a lock; the transaction claim still decides races."""
        return (
            await self.database.fetchval(
                "SELECT 1 FROM processed_events WHERE consumer_name = $1 AND event_id = $2",
                self.consumer_name,
                event.event_id,
            )
            is not None
        )

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    def stop(self) -> None:
        self._running = False

    async def run_forever(self) -> None:
        await self.event_bus.create_consumer_group(self.consumer_name)
        logger.info("consumer started", extra={"consumer": self.consumer_name})

        last_reclaim_time = 0.0
        while self._running:
            try:
                # Every delivery counts towards the dead letter. While the database is down
                # no event can succeed, so we deliver nothing and wait. Poison events still
                # reach the dead letter: they fail while the database is healthy.
                if not await self.database.is_healthy():
                    logger.warning(
                        "database is down, waiting before handling events",
                        extra={"consumer": self.consumer_name},
                    )
                    await asyncio.sleep(self.error_pause_seconds)
                    continue

                # Every couple of seconds: retry failed messages whose back-off is over,
                # dead-letter the ones out of retries, and take over a crashed worker's messages.
                if time.monotonic() - last_reclaim_time >= self.reclaim_interval_seconds:
                    await self.reclaim_pending_messages()
                    last_reclaim_time = time.monotonic()

                messages = await self.event_bus.read_new_messages(
                    self.consumer_name, self.worker_name, block_ms=self.read_block_ms
                )
                for message in messages:
                    await self._process_message(message)
            except asyncio.CancelledError:
                break
            except Exception as error:
                logger.exception("consumer loop error, retrying soon", extra={"consumer": self.consumer_name})
                if is_missing_group_error(error):
                    await self._recreate_consumer_group()
                await asyncio.sleep(self.error_pause_seconds)

        logger.info("consumer stopped", extra={"consumer": self.consumer_name})

    async def _recreate_consumer_group(self) -> None:
        """
        Create our group again after Redis lost it. It starts at the oldest entry of the
        stream; events we already handled are skipped by the `processed_events` check.
        """
        try:
            await self.event_bus.create_consumer_group(self.consumer_name)
        except Exception:
            # Redis may still be starting. The next loop round gets NOGROUP again and retries.
            logger.exception(
                "could not create the lost consumer group", extra={"consumer": self.consumer_name}
            )

    # ------------------------------------------------------------------
    # Reclaim step: pending messages (failed earlier, or left by a crashed worker)
    # ------------------------------------------------------------------
    async def reclaim_pending_messages(self) -> None:
        """Look at the pending list once and retry / dead-letter every message that is due."""
        pending_messages = await self.event_bus.list_pending(self.consumer_name, self.pending_batch_size)
        for pending in pending_messages:
            action = decide_pending_action(
                pending,
                self.worker_name,
                max_retries=self.settings.consumer_max_retries,
                base_seconds=self.settings.consumer_retry_base_seconds,
            )
            if action == ACTION_RETRY:
                await self._retry_pending_message(pending)
            elif action == ACTION_DEAD_LETTER:
                await self._dead_letter_pending_message(pending)
            # ACTION_WAIT: back-off not over yet, look again next time

    async def _claim_one(self, pending: PendingMessage) -> ReceivedMessage | None:
        """Take ownership of one pending message (None if another worker was faster or it is gone)."""
        min_idle_ms = int(
            required_idle_seconds(pending, self.worker_name, self.settings.consumer_retry_base_seconds) * 1000
        )
        claimed = await self.event_bus.claim_messages(
            self.consumer_name, self.worker_name, [pending.message_id], min_idle_ms
        )
        return claimed[0] if claimed else None

    async def _retry_pending_message(self, pending: PendingMessage) -> None:
        """Deliver a failed (or abandoned) message to our handler once more."""
        message = await self._claim_one(pending)
        if message is None:
            return
        logger.info(
            "retrying pending event",
            extra={
                "consumer": self.consumer_name,
                "message_id": message.message_id,
                "delivery_count": pending.delivery_count + 1,
            },
        )
        await self._process_message(message)

    async def _dead_letter_pending_message(self, pending: PendingMessage) -> None:
        """The message used up all its retries: park it in the dead letter, then acknowledge it."""
        message = await self._claim_one(pending)
        if message is None:
            return
        event = message.event
        event_type = event.event_type if event else "unparseable"
        last_error = self._last_error_by_message_id.get(message.message_id, "unknown error")
        error_message = f"failed after {pending.delivery_count} deliveries: {last_error}"
        try:
            await self._dead_letter(event, message.raw_data, error_message)
        except Exception:
            # Neither handled nor safely parked. Do NOT ack (the event would be lost):
            # it stays pending and the next reclaim step tries to dead-letter it again.
            logger.exception(
                "could not save dead letter, leaving message pending",
                extra={"consumer": self.consumer_name, "message_id": message.message_id},
            )
            EVENTS_CONSUMED.labels(self.consumer_name, event_type, "left_pending").inc()
            return
        EVENTS_CONSUMED.labels(self.consumer_name, event_type, "dead_letter").inc()
        await self.event_bus.acknowledge(self.consumer_name, message.message_id)
        self._last_error_by_message_id.pop(message.message_id, None)

    # ------------------------------------------------------------------
    # One message
    # ------------------------------------------------------------------
    async def _process_message(self, message: ReceivedMessage) -> None:
        """
        Handle one message ONCE. Success -> acknowledge.
        Failure -> do NOT acknowledge and do NOT sleep: the message stays pending and
        `reclaim_pending_messages` delivers it again after its back-off.
        """
        event = message.event

        if event is None:  # broken JSON -> straight to dead letter (retrying cannot fix it)
            await self._dead_letter(None, message.raw_data, "could not parse event JSON")
            await self.event_bus.acknowledge(self.consumer_name, message.message_id)
            return

        if self.interested_event_types and event.event_type not in self.interested_event_types:
            await self.event_bus.acknowledge(self.consumer_name, message.message_id)
            return

        try:
            outcome = await self._handle_once(event)
        except Exception as error:  # noqa: BLE001 - we want to catch everything here
            self._remember_error(message.message_id, error)
            logger.exception(
                "event handling failed, leaving it pending for a later retry",
                extra={
                    "consumer": self.consumer_name,
                    "event_id": event.event_id,
                    "event_type": event.event_type,
                    "message_id": message.message_id,
                },
            )
            EVENTS_CONSUMED.labels(self.consumer_name, event.event_type, "retry").inc()
            return

        EVENTS_CONSUMED.labels(self.consumer_name, event.event_type, outcome).inc()
        # Acknowledge only AFTER commit
        await self.event_bus.acknowledge(self.consumer_name, message.message_id)
        self._last_error_by_message_id.pop(message.message_id, None)

    def _remember_error(self, message_id: str, error: Exception) -> None:
        """Keep the latest error per message (bounded, so a flood of failures cannot eat memory)."""
        if len(self._last_error_by_message_id) >= 10_000:
            self._last_error_by_message_id.clear()
        self._last_error_by_message_id[message_id] = repr(error)[:500]

    async def _handle_once(self, event: DomainEvent) -> str:
        parent_context = extract_trace_context(event.trace_context)
        with tracer.start_as_current_span(
            f"consume {event.event_type}", context=parent_context, kind=SpanKind.CONSUMER
        ) as span:
            span.set_attribute("messaging.consumer", self.consumer_name)
            span.set_attribute("event.id", event.event_id)
            span.set_attribute("event.type", event.event_type)
            if event.call_id:
                span.set_attribute("call.id", event.call_id)

            started = time.perf_counter()
            try:
                prepared = None
                if self._prepare_is_overridden():
                    if await self._already_processed(event):
                        span.set_attribute("event.duplicate", True)
                        return "duplicate"
                    prepared = await self.prepare(event)

                async with self.database.transaction() as connection:
                    first_time = await connection.fetchval(
                        """
                        INSERT INTO processed_events (consumer_name, event_id, tenant_id)
                        VALUES ($1, $2, (SELECT id FROM tenants WHERE id = $3))
                        ON CONFLICT DO NOTHING
                        RETURNING event_id
                        """,
                        self.consumer_name,
                        event.event_id,
                        known_tenant_uuid(event),
                    )
                    if first_time is None:
                        span.set_attribute("event.duplicate", True)
                        return "duplicate"

                    await self.handle_prepared(event, connection, prepared)
            except Exception as error:
                span.record_exception(error)
                span.set_status(Status(StatusCode.ERROR, str(error)))
                raise

            EVENT_PROCESSING_SECONDS.labels(self.consumer_name, event.event_type).observe(
                time.perf_counter() - started
            )
            age = (datetime.now(timezone.utc) - event.occurred_at).total_seconds()
            EVENT_END_TO_END_SECONDS.labels(self.consumer_name, event.event_type).observe(max(age, 0))
            return "success"

    async def _dead_letter(self, event: DomainEvent | None, raw_data: str, error_message: str) -> None:
        logger.error(
            "sending event to dead letter", extra={"consumer": self.consumer_name, "error": error_message}
        )
        if event is not None:
            envelope = mask_dead_letter_envelope(event.model_dump(mode="json"))
            stream_data = json.dumps(envelope)
        else:
            stream_data = mask_dead_letter_value(raw_data)
            envelope = {"raw": stream_data}
        try:
            await self.database.execute(
                """
                INSERT INTO dead_letter_events (consumer_name, event_id, event_type, envelope, error_message, tenant_id)
                VALUES ($1, $2, $3, $4, $5, (SELECT id FROM tenants WHERE id = $6))
                """,
                self.consumer_name,
                event.event_id if event else None,
                event.event_type if event else None,
                envelope,
                error_message,
                known_tenant_uuid(event),
            )
        finally:
            await self.event_bus.publish_dead_letter(self.consumer_name, stream_data, error_message)
