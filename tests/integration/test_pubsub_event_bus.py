"""
PubSubEventBus against the local Pub/Sub EMULATOR.

Start it first:   docker compose --profile emulators up -d pubsub-emulator   (host port 8085)
Needs:            pip install -r requirements-gcp.txt
Skips (does not fail) when the emulator or the google library is missing.

Every test uses unique topic names, so runs never see each other's messages.
"""

import asyncio
import socket
import time
import uuid

import pytest

pytest.importorskip("google.cloud.pubsub_v1")

from shared.events.domain_event import DomainEvent  # noqa: E402
from shared.events.pubsub_event_bus import PubSubEventBus  # noqa: E402
from shared.tenancy import DEFAULT_TENANT_ID  # noqa: E402

EMULATOR_HOST = "localhost"
EMULATOR_PORT = 8085
PROJECT_ID = "voice-agent-local"
GROUP_NAME = "test-consumer"


def emulator_is_reachable() -> bool:
    try:
        with socket.create_connection((EMULATOR_HOST, EMULATOR_PORT), timeout=1):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not emulator_is_reachable(), reason="Pub/Sub emulator not running on localhost:8085"
)


def make_event(name: str) -> DomainEvent:
    return DomainEvent(
        event_type="test.happened",
        source_service="integration-test",
        tenant_id=DEFAULT_TENANT_ID,
        payload={"name": name},
    )


def make_bus() -> PubSubEventBus:
    suffix = uuid.uuid4().hex[:8]
    return PubSubEventBus(
        project_id=PROJECT_ID,
        topic_name=f"events-{suffix}",
        dead_letter_topic_name=f"events-{suffix}-dlq",
        emulator_host=f"{EMULATOR_HOST}:{EMULATOR_PORT}",
    )


async def read_until(bus: PubSubEventBus, expected_count: int, timeout_seconds: float = 15) -> list:
    """Pull until we have `expected_count` messages (the emulator may return them in pieces)."""
    messages = []
    deadline = time.monotonic() + timeout_seconds
    while len(messages) < expected_count and time.monotonic() < deadline:
        messages.extend(await bus.read_new_messages(GROUP_NAME, "worker-1", count=10, block_ms=2000))
    return messages


def test_publish_read_acknowledge():
    async def scenario():
        bus = make_bus()
        try:
            await bus.create_consumer_group(GROUP_NAME)
            await bus.create_consumer_group(GROUP_NAME)  # second call is a no-op (like BUSYGROUP)
            assert await bus.is_healthy()

            event = make_event("first")
            await bus.publish(event)

            messages = await read_until(bus, 1)
            assert len(messages) == 1
            assert messages[0].event.event_id == event.event_id
            assert messages[0].event.tenant_id == DEFAULT_TENANT_ID

            pending = await bus.list_pending(GROUP_NAME)
            assert [entry.message_id for entry in pending] == [messages[0].message_id]
            assert pending[0].delivery_count == 1

            await bus.acknowledge(GROUP_NAME, messages[0].message_id)
            assert await bus.list_pending(GROUP_NAME) == []
            assert await bus.stream_health() == []
            assert await bus.trim_acknowledged() == 0
        finally:
            await bus.close()

    asyncio.run(scenario())


def test_failed_message_is_redelivered_with_higher_delivery_count():
    async def scenario():
        bus = make_bus()
        try:
            await bus.create_consumer_group(GROUP_NAME)
            event = make_event("flaky")
            await bus.publish(event)
            first_delivery = (await read_until(bus, 1))[0]

            # The handler "failed": no ack. Not idle long enough yet -> nothing to claim.
            assert (
                await bus.claim_messages(
                    GROUP_NAME, "worker-1", [first_delivery.message_id], min_idle_ms=60_000
                )
                == []
            )

            await asyncio.sleep(0.3)
            pending = await bus.list_pending(GROUP_NAME)
            assert pending[0].idle_ms >= 300

            claimed = await bus.claim_messages(
                GROUP_NAME, "worker-1", [pending[0].message_id], min_idle_ms=200
            )
            assert len(claimed) == 1
            assert claimed[0].event.event_id == event.event_id
            assert (await bus.list_pending(GROUP_NAME))[0].delivery_count == 2

            await bus.acknowledge(GROUP_NAME, claimed[0].message_id)
            assert await bus.list_pending(GROUP_NAME) == []
        finally:
            await bus.close()

    asyncio.run(scenario())


def test_nacked_message_comes_back_from_pubsub():
    """close() nacks held messages; a new bus on the same subscription gets them again (crashed worker case)."""

    async def scenario():
        first_bus = make_bus()
        topic_name = first_bus.topic_name
        await first_bus.create_consumer_group(GROUP_NAME)
        event = make_event("redeliver-me")
        await first_bus.publish(event)
        assert len(await read_until(first_bus, 1)) == 1
        await first_bus.close()  # never acknowledged -> nacked back to Pub/Sub

        second_bus = PubSubEventBus(
            project_id=PROJECT_ID,
            topic_name=topic_name,
            dead_letter_topic_name=f"{topic_name}-dlq",
            emulator_host=f"{EMULATOR_HOST}:{EMULATOR_PORT}",
        )
        try:
            redelivered = await read_until(second_bus, 1)
            assert [message.event.event_id for message in redelivered] == [event.event_id]
            await second_bus.acknowledge(GROUP_NAME, redelivered[0].message_id)
        finally:
            await second_bus.close()

    asyncio.run(scenario())


def test_dead_letter_is_published_to_the_dead_letter_topic():
    async def scenario():
        bus = make_bus()
        try:
            await bus.create_consumer_group(GROUP_NAME)  # also creates the dead-letter topic
            dead_letter_subscription = bus.subscriber.subscription_path(
                PROJECT_ID, f"{bus.topic_name}-dlq-reader"
            )
            await asyncio.to_thread(
                bus.subscriber.create_subscription,
                request={"name": dead_letter_subscription, "topic": bus.dead_letter_topic_path},
            )

            await bus.publish_dead_letter("test-consumer", '{"broken": true}', "RuntimeError('boom')")

            received = []
            deadline = time.monotonic() + 15
            while not received and time.monotonic() < deadline:
                response = await asyncio.to_thread(
                    bus.subscriber.pull,
                    request={"subscription": dead_letter_subscription, "max_messages": 10},
                    timeout=5,
                )
                received.extend(response.received_messages)
            assert len(received) == 1
            assert received[0].message.data == b'{"broken": true}'
            assert received[0].message.attributes["consumer"] == "test-consumer"
            assert received[0].message.attributes["error"] == "RuntimeError('boom')"
        finally:
            await bus.close()

    asyncio.run(scenario())
