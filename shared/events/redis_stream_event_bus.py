"""
Event bus built on REDIS STREAMS.

Why streams? They keep messages until every consumer group has
acknowledged them, support consumer groups (each service gets its own
copy of every event) and let us re-claim messages from crashed workers.

The rest of the code only depends on the small `EventBus` interface
(Dependency Inversion - the "D" in SOLID). `create_event_bus()` is the
factory that picks the real implementation.

Reliability rules (docs/CONTRACTS.md "Batch 2"):
    - A failed message stays PENDING (not acknowledged). The consumer looks at
      `list_pending` and re-delivers it with `claim_messages` after a back-off
      (see shared/events/retry_policy.py). Nothing sleeps, nothing blocks.
    - `publish` never cuts the stream (no MAXLEN). The scheduler job
      `trim_event_stream` calls `trim_acknowledged`, which only removes entries
      every group has read AND acknowledged (shared/events/stream_trim.py).
    - The DEAD-LETTER stream still uses MAXLEN 10 000: it is only a copy for
      humans to look at. The real record of every dead letter is the
      `dead_letter_events` table, so cutting old DLQ stream entries loses nothing.
"""

import redis.asyncio as redis
from redis.exceptions import RedisError, ResponseError

from shared.events.base import EventBus, GroupHealth, PendingMessage, ReceivedMessage
from shared.events.domain_event import DomainEvent
from shared.events.stream_trim import GroupTrimInfo, choose_trim_min_id
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.metrics import EVENTS_PUBLISHED

logger = get_logger(__name__)

DEAD_LETTER_STREAM_MAX_LENGTH = 10_000


class RedisStreamEventBus(EventBus):
    """Keep deliveries pending until acknowledged and trim only safely read entries."""

    def __init__(self, redis_url: str, stream_name: str, dead_letter_stream_name: str):
        self.client = redis.from_url(redis_url, decode_responses=True)
        self.stream_name = stream_name
        self.dead_letter_stream_name = dead_letter_stream_name

    # ------------------------------------------------------------------
    # Publishing and reading
    # ------------------------------------------------------------------
    async def publish(self, event: DomainEvent) -> str:
        # No MAXLEN here on purpose: trimming is done by trim_acknowledged (never drops unread events).
        message_id = await self.client.xadd(
            self.stream_name,
            {"event_type": event.event_type, "event": event.to_json()},
        )
        EVENTS_PUBLISHED.labels(event_type=event.event_type).inc()
        return message_id

    async def create_consumer_group(self, group_name: str) -> None:
        try:
            # id="0" -> a NEW group also receives events that were published before it existed
            await self.client.xgroup_create(self.stream_name, group_name, id="0", mkstream=True)
            logger.info("consumer group created", extra={"group": group_name})
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):  # BUSYGROUP = group already exists, that's fine
                raise

    async def read_new_messages(
        self, group_name: str, consumer_name: str, count: int = 10, block_ms: int = 2000
    ) -> list[ReceivedMessage]:
        response = await self.client.xreadgroup(
            group_name, consumer_name, {self.stream_name: ">"}, count=count, block=block_ms
        )
        messages = []
        for _stream, entries in response or []:
            for message_id, fields in entries:
                messages.append(self._to_received_message(message_id, fields))
        return messages

    async def acknowledge(self, group_name: str, message_id: str) -> None:
        await self.client.xack(self.stream_name, group_name, message_id)

    async def publish_dead_letter(self, consumer_name: str, raw_data: str, error_message: str) -> None:
        await self.client.xadd(
            self.dead_letter_stream_name,
            {"consumer": consumer_name, "event": raw_data, "error": error_message[:1000]},
            maxlen=DEAD_LETTER_STREAM_MAX_LENGTH,  # fine here: dead_letter_events (Postgres) is the real record
            approximate=True,
        )

    # ------------------------------------------------------------------
    # Pending messages (non-blocking retries + crashed workers)
    # ------------------------------------------------------------------
    async def list_pending(self, group_name: str, count: int = 100) -> list[PendingMessage]:
        # Extended XPENDING: XPENDING <stream> <group> - + <count> -> id, owner, idle ms, delivery count
        entries = await self.client.xpending_range(
            self.stream_name, group_name, min="-", max="+", count=count
        )
        return [
            PendingMessage(
                message_id=entry["message_id"],
                idle_ms=int(entry["time_since_delivered"]),
                delivery_count=int(entry["times_delivered"]),
                consumer_name=entry["consumer"],
            )
            for entry in entries
        ]

    async def claim_messages(
        self, group_name: str, consumer_name: str, message_ids: list[str], min_idle_ms: int
    ) -> list[ReceivedMessage]:
        if not message_ids:
            return []
        # XCLAIM only takes messages that are STILL idle >= min_idle_ms, so two workers
        # never claim the same message at the same moment. It also adds 1 to the delivery count.
        entries = await self.client.xclaim(
            self.stream_name, group_name, consumer_name, min_idle_time=min_idle_ms, message_ids=message_ids
        )
        # An entry that no longer exists in the stream comes back without fields: skip it.
        return [self._to_received_message(message_id, fields) for message_id, fields in entries if fields]

    # ------------------------------------------------------------------
    # Stream health + safe trimming (scheduler jobs)
    # ------------------------------------------------------------------
    async def stream_health(self) -> list[GroupHealth]:
        groups = await self._read_groups()
        return [
            GroupHealth(group=group["name"], lag=group.get("lag"), pending=int(group["pending"]))
            for group in groups
        ]

    async def stream_length(self) -> int | None:
        return int(await self.client.xlen(self.stream_name))

    async def trim_acknowledged(self) -> int:
        groups = await self._read_groups()
        trim_infos = []
        for group in groups:
            trim_infos.append(
                GroupTrimInfo(
                    group=group["name"],
                    last_delivered_id=group["last-delivered-id"],
                    lag=group.get("lag"),
                    oldest_pending_id=await self._oldest_pending_id(group["name"]),
                )
            )
        min_id = choose_trim_min_id(trim_infos)
        if min_id is None:
            return 0
        deleted_count = await self.client.xtrim(self.stream_name, minid=min_id, approximate=False)
        logger.info("event stream trimmed", extra={"min_id": min_id, "deleted_count": deleted_count})
        return int(deleted_count)

    async def _read_groups(self) -> list[dict]:
        """XINFO GROUPS, or [] when the stream does not exist yet."""
        try:
            return await self.client.xinfo_groups(self.stream_name)
        except ResponseError as error:
            if "no such key" in str(error).lower():
                return []
            raise

    async def _oldest_pending_id(self, group_name: str) -> str | None:
        """Summary XPENDING: the smallest pending id of the group, or None."""
        summary = await self.client.xpending(self.stream_name, group_name)
        if not summary or not summary.get("pending"):
            return None
        return summary.get("min")

    # ------------------------------------------------------------------
    # Housekeeping
    # ------------------------------------------------------------------
    async def is_healthy(self) -> bool:
        try:
            return bool(await self.client.ping())
        except (RedisError, OSError):
            return False

    async def close(self) -> None:
        await self.client.aclose()

    @staticmethod
    def _to_received_message(message_id: str, fields: dict) -> ReceivedMessage:
        raw_data = fields.get("event", "")
        try:
            event = DomainEvent.from_json(raw_data)
        except (ValueError, TypeError, OverflowError, RecursionError):
            # Bad JSON, invalid envelopes, and invalid schema versions are poison
            # messages. Preserve their raw data so the consumer can quarantine them.
            event = None
        return ReceivedMessage(message_id=message_id, event=event, raw_data=raw_data)
