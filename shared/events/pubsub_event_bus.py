"""
Google Cloud Pub/Sub adapter for the `EventBus` interface (OPTIONAL).

The diagram box is "Cloud Pub/Sub - Domain events / subscriptions,
Dead-letter routing". Locally we run Redis Streams (no account needed); in
Google Cloud you set EVENT_BUS_PROVIDER=pubsub and this class is used
instead. No other code changes, because every service only knows `EventBus`.

How the Redis ideas map to Pub/Sub:
    stream "domain-events"           -> topic   "domain-events"
    consumer group "audit-writer"    -> subscription "domain-events-audit-writer"
    XACK                             -> acknowledge(ack_id)
    dead-letter stream               -> topic "domain-events-dlq" (you can ALSO
                                        set a dead-letter policy on each
                                        subscription for native DLQ routing)

Retries (list_pending / claim_messages) - the important difference:
    Redis keeps a shared "pending list" we can query. Pub/Sub does not: it
    LEASES a pulled message to us until its ack deadline (60 s here) and
    redelivers it by itself when the lease runs out. So this adapter keeps a
    small IN-PROCESS list of the messages it pulled and that were not
    acknowledged yet ("held" messages):
        list_pending   -> the held messages, with idle time + delivery count
        claim_messages -> extend the lease (modify_ack_deadline) and hand the
                          SAME message back for another try
    The consumer's back-off rules (shared/events/retry_policy.py) therefore
    work unchanged. Crashed workers need nothing from us: their lease expires
    and Pub/Sub redelivers the message to another worker.

    Delivery count: `message.delivery_attempt` is only filled in by Pub/Sub
    when the subscription has a dead-letter policy. Without one (e.g. on the
    emulator) we count pulls per Pub/Sub message_id in this process. That
    counter starts at 0 again after a restart, so a poison message can get a
    few extra tries - never fewer. On close() every held message is NACKed
    (ack deadline 0) so Pub/Sub redelivers it to another worker right away.

Stream health / trimming: Pub/Sub has no "lag per subscription" API on the
emulator (in Google Cloud use the Cloud Monitoring metric
`subscription/num_undelivered_messages`), so `stream_health` returns [] and
`stream_length` None. Pub/Sub deletes acknowledged messages itself, so
`trim_acknowledged` returns 0.

Configuration: `settings.pubsub_project_id` (required) and
`settings.pubsub_emulator_host` (e.g. "localhost:8085"; when set we export
PUBSUB_EMULATOR_HOST before the clients are created, which is how the google
library finds the emulator). Topics and subscriptions are created on demand.

The google library is imported LAZILY (inside __init__), so it is only needed
when this provider is selected: `pip install -r requirements-gcp.txt`. The
google client is synchronous; we call it through `asyncio.to_thread` so the
event loop is never blocked.

Tested against the Pub/Sub emulator: tests/integration/test_pubsub_event_bus.py.
"""

import asyncio
import os
import time
from dataclasses import dataclass

from shared.config import Settings
from shared.events.domain_event import DomainEvent
from shared.events.base import EventBus, GroupHealth, PendingMessage, ReceivedMessage
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.metrics import EVENTS_PUBLISHED

logger = get_logger(__name__)

ACK_DEADLINE_SECONDS = 60


@dataclass
class HeldMessage:
    """A message we pulled and did not acknowledge yet (we still hold its lease)."""

    group_name: str
    pubsub_message_id: str
    message: ReceivedMessage  # message.message_id is the ack_id
    delivered_at: float  # time.monotonic() of the last delivery to our handler
    delivery_count: int


class PubSubEventBus(EventBus):
    """Adapt event publishing and consumer delivery to Google Cloud Pub/Sub."""

    def __init__(
        self, project_id: str, topic_name: str, dead_letter_topic_name: str, emulator_host: str = ""
    ):
        if not project_id:
            raise ValueError("PUBSUB_PROJECT_ID must be set when EVENT_BUS_PROVIDER=pubsub")
        if emulator_host:
            # Must be set BEFORE the clients are created: the library reads it at construction.
            os.environ["PUBSUB_EMULATOR_HOST"] = emulator_host

        # Lazy import: only needed when this provider is chosen.
        from google.api_core.exceptions import AlreadyExists, DeadlineExceeded
        from google.cloud import pubsub_v1

        self._already_exists_error = AlreadyExists
        self._deadline_exceeded_error = DeadlineExceeded
        self.project_id = project_id
        self.publisher = pubsub_v1.PublisherClient()
        self.subscriber = pubsub_v1.SubscriberClient()
        self.topic_name = topic_name
        self.topic_path = self.publisher.topic_path(project_id, topic_name)
        self.dead_letter_topic_path = self.publisher.topic_path(project_id, dead_letter_topic_name)
        # ack_id -> message we pulled but did not acknowledge yet
        self._held_messages: dict[str, HeldMessage] = {}
        # Pub/Sub message_id -> how often we pulled it (used when delivery_attempt is not available)
        self._pull_count_by_message_id: dict[str, int] = {}

    def _subscription_path(self, group_name: str) -> str:
        return self.subscriber.subscription_path(self.project_id, f"{self.topic_name}-{group_name}")

    # ------------------------------------------------------------------
    # Topics and subscriptions
    # ------------------------------------------------------------------
    async def ensure_topics(self) -> None:
        """Create the event topic and the dead-letter topic if they do not exist yet."""
        for topic_path in (self.topic_path, self.dead_letter_topic_path):
            try:
                await asyncio.to_thread(self.publisher.create_topic, request={"name": topic_path})
                logger.info("pubsub topic created", extra={"topic": topic_path})
            except self._already_exists_error:
                pass

    async def create_consumer_group(self, group_name: str) -> None:
        await self.ensure_topics()
        try:
            await asyncio.to_thread(
                self.subscriber.create_subscription,
                request={
                    "name": self._subscription_path(group_name),
                    "topic": self.topic_path,
                    "ack_deadline_seconds": ACK_DEADLINE_SECONDS,
                },
            )
            logger.info("pubsub subscription created", extra={"group": group_name})
        except self._already_exists_error:
            pass  # same as Redis BUSYGROUP: the subscription already exists

    # ------------------------------------------------------------------
    # Publishing and reading
    # ------------------------------------------------------------------
    async def publish(self, event: DomainEvent) -> str:
        future = self.publisher.publish(
            self.topic_path,
            event.to_json().encode("utf-8"),
            event_type=event.event_type,  # message attribute, usable in subscription filters
            tenant_id=event.tenant_id or "",
        )
        message_id = await asyncio.to_thread(future.result)
        EVENTS_PUBLISHED.labels(event_type=event.event_type).inc()
        return message_id

    async def read_new_messages(self, group_name, consumer_name, count=10, block_ms=2000):
        try:
            response = await asyncio.to_thread(
                self.subscriber.pull,
                request={"subscription": self._subscription_path(group_name), "max_messages": count},
                timeout=max(block_ms / 1000, 1),
            )
        except self._deadline_exceeded_error:
            return []  # nothing arrived in time - same as an empty XREADGROUP

        messages = []
        for received in response.received_messages:
            message = self._to_received_message(received)
            self._hold(group_name, received, message)
            messages.append(message)
        return messages

    def _hold(self, group_name: str, received, message: ReceivedMessage) -> None:
        """Remember a pulled message until it is acknowledged (see module docstring)."""
        pubsub_message_id = received.message.message_id
        # A redelivery (our lease ran out) has a NEW ack_id: forget the old one.
        for ack_id, held in list(self._held_messages.items()):
            if held.pubsub_message_id == pubsub_message_id:
                del self._held_messages[ack_id]

        self._pull_count_by_message_id[pubsub_message_id] = (
            self._pull_count_by_message_id.get(pubsub_message_id, 0) + 1
        )
        # delivery_attempt is 0 unless the subscription has a dead-letter policy
        delivery_count = received.delivery_attempt or self._pull_count_by_message_id[pubsub_message_id]
        self._held_messages[message.message_id] = HeldMessage(
            group_name=group_name,
            pubsub_message_id=pubsub_message_id,
            message=message,
            delivered_at=time.monotonic(),
            delivery_count=delivery_count,
        )

    async def acknowledge(self, group_name: str, message_id: str) -> None:
        await asyncio.to_thread(
            self.subscriber.acknowledge,
            request={"subscription": self._subscription_path(group_name), "ack_ids": [message_id]},
        )
        held = self._held_messages.pop(message_id, None)
        if held is not None:
            self._pull_count_by_message_id.pop(held.pubsub_message_id, None)

    async def publish_dead_letter(self, consumer_name: str, raw_data: str, error_message: str) -> None:
        future = self.publisher.publish(
            self.dead_letter_topic_path,
            raw_data.encode("utf-8"),
            consumer=consumer_name,
            error=error_message[:1000],
        )
        await asyncio.to_thread(future.result)

    # ------------------------------------------------------------------
    # Pending messages = the messages this process holds (see module docstring)
    # ------------------------------------------------------------------
    async def list_pending(self, group_name: str, count: int = 100) -> list[PendingMessage]:
        now = time.monotonic()
        pending = []
        for ack_id, held in self._held_messages.items():
            if held.group_name != group_name:
                continue
            pending.append(
                PendingMessage(
                    message_id=ack_id,
                    idle_ms=int((now - held.delivered_at) * 1000),
                    delivery_count=held.delivery_count,
                    consumer_name="",  # only this process can see it, so it is always "ours"
                )
            )
        pending.sort(key=lambda entry: entry.idle_ms, reverse=True)  # oldest first, like XPENDING
        return pending[:count]

    async def claim_messages(self, group_name, consumer_name, message_ids, min_idle_ms):
        now = time.monotonic()
        claimable: list[HeldMessage] = []
        for ack_id in message_ids:
            held = self._held_messages.get(ack_id)
            if held is None or held.group_name != group_name:
                continue
            if (now - held.delivered_at) * 1000 < min_idle_ms:
                continue
            claimable.append(held)
        if not claimable:
            return []

        # Renew the lease so Pub/Sub does not redeliver it elsewhere while we retry.
        await asyncio.to_thread(
            self.subscriber.modify_ack_deadline,
            request={
                "subscription": self._subscription_path(group_name),
                "ack_ids": [held.message.message_id for held in claimable],
                "ack_deadline_seconds": ACK_DEADLINE_SECONDS,
            },
        )
        for held in claimable:
            held.delivery_count += 1  # same meaning as XCLAIM raising the delivery count
            held.delivered_at = now
        return [held.message for held in claimable]

    # ------------------------------------------------------------------
    # Health / trimming: not available on Pub/Sub (see module docstring)
    # ------------------------------------------------------------------
    async def stream_health(self) -> list[GroupHealth]:
        return []

    async def stream_length(self) -> int | None:
        return None

    async def trim_acknowledged(self) -> int:
        return 0  # Pub/Sub removes acknowledged messages by itself

    async def is_healthy(self) -> bool:
        try:
            await asyncio.to_thread(self.publisher.get_topic, request={"topic": self.topic_path})
            return True
        except Exception:
            return False

    async def close(self) -> None:
        await self._nack_held_messages()
        await asyncio.to_thread(self.publisher.stop)
        await asyncio.to_thread(self.subscriber.close)

    async def _nack_held_messages(self) -> None:
        """Give every unacknowledged message back to Pub/Sub now (ack deadline 0 = redeliver right away)."""
        ack_ids_by_group: dict[str, list[str]] = {}
        for ack_id, held in self._held_messages.items():
            ack_ids_by_group.setdefault(held.group_name, []).append(ack_id)
        for group_name, ack_ids in ack_ids_by_group.items():
            try:
                await asyncio.to_thread(
                    self.subscriber.modify_ack_deadline,
                    request={
                        "subscription": self._subscription_path(group_name),
                        "ack_ids": ack_ids,
                        "ack_deadline_seconds": 0,
                    },
                )
            except Exception:
                logger.exception("could not nack held pubsub messages", extra={"group": group_name})
        self._held_messages.clear()

    @staticmethod
    def _to_received_message(received) -> ReceivedMessage:
        raw_data = received.message.data.decode("utf-8", errors="replace")
        try:
            event = DomainEvent.from_json(raw_data)
        except Exception:
            event = None
        # The ack_id is what we need to acknowledge later, so it is our message id.
        return ReceivedMessage(message_id=received.ack_id, event=event, raw_data=raw_data)


def create_pubsub_event_bus(settings: Settings) -> PubSubEventBus:
    return PubSubEventBus(
        project_id=settings.pubsub_project_id,
        topic_name=settings.event_stream_name,
        dead_letter_topic_name=settings.dead_letter_stream_name,
        emulator_host=settings.pubsub_emulator_host,
    )
