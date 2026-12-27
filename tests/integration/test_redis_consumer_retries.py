"""
Non-blocking consumer retries + safe trimming against the REAL Redis (localhost:6390).

Proves (review findings F15/F16):
    - a failing event does NOT block the next event of the same consumer
    - the failing event is delivered 1 + consumer_max_retries times, then dead-lettered and acknowledged
    - trim_acknowledged never removes entries a group has not acknowledged
    - a running consumer continues after its stream and group were deleted

Uses unique stream names and deletes them afterwards. The database is a small
fake (the processed_events / dead_letter_events SQL is not what we test here).
Skips when Redis is not reachable.
"""

import asyncio
import socket
import time
import uuid
from contextlib import asynccontextmanager

import pytest

from shared.config import Settings
from shared.events.base_consumer import BaseEventConsumer
from shared.events.domain_event import DomainEvent
from shared.events.event_bus import RedisStreamEventBus
from shared.tenancy import DEFAULT_TENANT_ID

REDIS_URL = "redis://localhost:6390/0"


def redis_is_reachable() -> bool:
    try:
        with socket.create_connection(("localhost", 6390), timeout=1):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not redis_is_reachable(), reason="Redis not running on localhost:6390")


class FakeConnection:
    async def fetchval(self, query: str, *args):
        return args[1]  # "processed_events insert returned the event id" = first time we see it


class FakeDatabase:
    def __init__(self):
        self.dead_letters: list[tuple] = []

    @asynccontextmanager
    async def transaction(self):
        yield FakeConnection()

    async def execute(self, query: str, *args):
        self.dead_letters.append(args)

    async def is_healthy(self) -> bool:
        return True


class FlakyConsumer(BaseEventConsumer):
    consumer_name = "retry-test-consumer"
    reclaim_interval_seconds = 0.1
    error_pause_seconds = 0.1
    read_block_ms = 100

    def __init__(self, database, event_bus, settings):
        super().__init__(database, event_bus, settings)
        self.attempts_by_name: dict[str, int] = {}
        self.handled_at_by_name: dict[str, float] = {}

    async def handle_event(self, event, connection):
        name = event.payload["name"]
        self.attempts_by_name[name] = self.attempts_by_name.get(name, 0) + 1
        if name == "poison":
            raise RuntimeError("this event always fails")
        self.handled_at_by_name[name] = time.monotonic()


def make_event(name: str) -> DomainEvent:
    return DomainEvent(
        event_type="test.happened", source_service="test", tenant_id=DEFAULT_TENANT_ID, payload={"name": name}
    )


async def wait_for(condition, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.05)
    return condition()


def test_failing_event_does_not_block_and_is_dead_lettered():
    async def scenario():
        suffix = uuid.uuid4().hex[:8]
        bus = RedisStreamEventBus(REDIS_URL, f"test-events-{suffix}", f"test-events-{suffix}-dlq")
        settings = Settings(consumer_max_retries=2, consumer_retry_base_seconds=0.2)
        database = FakeDatabase()
        consumer = FlakyConsumer(database, bus, settings)
        await bus.create_consumer_group(consumer.consumer_name)
        try:
            started = time.monotonic()
            await bus.publish(make_event("poison"))
            await bus.publish(make_event("healthy"))
            runner = asyncio.create_task(consumer.run_forever())

            # The healthy event right behind the poison one is handled at once (no inline sleeping).
            assert await wait_for(lambda: "healthy" in consumer.handled_at_by_name, 2.0)
            assert consumer.handled_at_by_name["healthy"] - started < 1.0

            # The poison event: 1 delivery + 2 retries, then dead-lettered and acknowledged.
            assert await wait_for(lambda: len(database.dead_letters) == 1, 10.0)
            consumer.stop()
            await asyncio.wait_for(runner, 5)

            assert consumer.attempts_by_name == {"poison": 3, "healthy": 1}
            consumer_name, _event_id, event_type, _envelope, error_message, _tenant = database.dead_letters[0]
            assert consumer_name == "retry-test-consumer"
            assert event_type == "test.happened"
            assert "failed after 3 deliveries" in error_message and "always fails" in error_message
            assert await bus.list_pending(consumer.consumer_name) == []
            assert await bus.client.xlen(bus.dead_letter_stream_name) == 1

            health = await bus.stream_health()
            assert [(group.group, group.lag, group.pending) for group in health] == [
                ("retry-test-consumer", 0, 0)
            ]
        finally:
            await bus.client.delete(bus.stream_name, bus.dead_letter_stream_name)
            await bus.close()

    asyncio.run(scenario())


def test_trim_keeps_unread_and_unacknowledged_entries():
    async def scenario():
        suffix = uuid.uuid4().hex[:8]
        bus = RedisStreamEventBus(REDIS_URL, f"test-events-{suffix}", f"test-events-{suffix}-dlq")
        try:
            await bus.create_consumer_group("fast")
            await bus.create_consumer_group("slow")
            for number in range(6):
                await bus.publish(make_event(f"event-{number}"))

            # "fast" reads and acks everything; "slow" reads 3, acks only the first one.
            fast_messages = await bus.read_new_messages("fast", "fast-1", count=10, block_ms=100)
            for message in fast_messages:
                await bus.acknowledge("fast", message.message_id)
            slow_messages = await bus.read_new_messages("slow", "slow-1", count=3, block_ms=100)
            await bus.acknowledge("slow", slow_messages[0].message_id)

            deleted_count = await bus.trim_acknowledged()
            assert deleted_count == 1  # only entry 0: read + acked by both groups
            assert await bus.stream_length() == 5

            # the unacked entry of "slow" (entry 1) and its unread ones are still there
            remaining_ids = [entry_id for entry_id, _fields in await bus.client.xrange(bus.stream_name)]
            assert remaining_ids[0] == slow_messages[1].message_id

            health = {group.group: group for group in await bus.stream_health()}
            assert health["slow"].lag == 3 and health["slow"].pending == 2
            assert health["fast"].lag == 0 and health["fast"].pending == 0
        finally:
            await bus.client.delete(bus.stream_name, bus.dead_letter_stream_name)
            await bus.close()

    asyncio.run(scenario())


def test_consumer_continues_after_its_stream_and_group_are_deleted():
    async def scenario():
        suffix = uuid.uuid4().hex[:8]
        bus = RedisStreamEventBus(REDIS_URL, f"test-events-{suffix}", f"test-events-{suffix}-dlq")
        consumer = FlakyConsumer(FakeDatabase(), bus, Settings(consumer_max_retries=2))
        runner = asyncio.create_task(consumer.run_forever())
        try:
            await bus.publish(make_event("before"))
            assert await wait_for(lambda: "before" in consumer.handled_at_by_name, 3.0)

            await bus.client.delete(bus.stream_name)  # what a Redis restart without its data does
            await bus.publish(make_event("after"))
            assert await wait_for(lambda: "after" in consumer.handled_at_by_name, 5.0)
        finally:
            consumer.stop()
            await asyncio.wait_for(runner, 5)
            await bus.client.delete(bus.stream_name, bus.dead_letter_stream_name)
            await bus.close()

    asyncio.run(scenario())
