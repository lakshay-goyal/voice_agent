"""Prove Redis delivery, safe trimming, and failure handling offline; no Docker needed."""

import asyncio
import os

import pytest
from redis.exceptions import ConnectionError, ResponseError

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from shared.events.domain_event import DomainEvent
from shared.events.redis_stream_event_bus import RedisStreamEventBus
from shared.tenancy import DEFAULT_TENANT_ID


class FakeRedisClient:
    """Keep stream and pending state so adapter tests observe delivery outcomes."""

    def __init__(self):
        self.streams = {"events": {}, "dead-letters": {}}
        self.groups = {"audit": {"last-delivered-id": "0-0", "lag": 0}}
        self.pending = {}
        self.group_error = None
        self.info_error = None
        self.ping_error = None
        self.closed = False
        self.next_message_number = 100

    async def xadd(self, stream_name, fields, maxlen=None, approximate=False):
        message_id = f"{self.next_message_number}-0"
        self.next_message_number += 1
        entries = self.streams.setdefault(stream_name, {})
        entries[message_id] = dict(fields)
        if maxlen is not None:
            while len(entries) > maxlen:
                del entries[next(iter(entries))]
        return message_id

    async def xgroup_create(self, stream_name, group_name, id, mkstream):
        if self.group_error is not None:
            raise self.group_error
        if group_name in self.groups:
            raise ResponseError("BUSYGROUP Consumer Group name already exists")
        if mkstream:
            self.streams.setdefault(stream_name, {})
        self.groups[group_name] = {"last-delivered-id": id, "lag": 0}

    async def xreadgroup(self, group_name, consumer_name, streams, count, block):
        deliveries = []
        group = self.groups[group_name]
        for stream_name, start_id in streams.items():
            if start_id != ">":
                raise ValueError("Only new-message reads are supported by this fake")
            entries = [
                (message_id, fields)
                for message_id, fields in self.streams[stream_name].items()
                if self._stream_id(message_id) > self._stream_id(group["last-delivered-id"])
            ][:count]
            for message_id, fields in entries:
                group["last-delivered-id"] = message_id
                self.pending.setdefault(group_name, {})[message_id] = {
                    "consumer": consumer_name,
                    "time_since_delivered": 0,
                    "times_delivered": 1,
                }
            deliveries.append((stream_name, entries))
        return deliveries

    async def xclaim(self, stream_name, group_name, consumer_name, min_idle_time, message_ids):
        entries = []
        for message_id in message_ids:
            pending = self.pending.get(group_name, {}).get(message_id)
            if pending is None or pending["time_since_delivered"] < min_idle_time:
                continue
            pending["consumer"] = consumer_name
            pending["time_since_delivered"] = 0
            pending["times_delivered"] += 1
            entries.append((message_id, self.streams[stream_name].get(message_id, {})))
        return entries

    async def xinfo_groups(self, stream_name):
        if self.info_error is not None:
            raise self.info_error
        if stream_name not in self.streams:
            raise ResponseError("ERR no such key")
        return [
            {"name": name, **group, "pending": len(self.pending.get(name, {}))}
            for name, group in self.groups.items()
        ]

    async def xpending(self, stream_name, group_name):
        pending = self.pending.get(group_name, {})
        oldest = min(pending, key=self._stream_id) if pending else None
        return {"pending": len(pending), "min": oldest}

    async def xtrim(self, stream_name, minid, approximate):
        entries = self.streams[stream_name]
        removable = [
            message_id for message_id in entries if self._stream_id(message_id) < self._stream_id(minid)
        ]
        for message_id in removable:
            del entries[message_id]
        return len(removable)

    async def ping(self):
        if self.ping_error is not None:
            raise self.ping_error
        return not self.closed

    async def aclose(self):
        self.closed = True

    @staticmethod
    def _stream_id(message_id):
        return tuple(int(part) for part in message_id.split("-"))


@pytest.fixture
def redis_client(monkeypatch):
    client = FakeRedisClient()
    monkeypatch.setattr("shared.events.redis_stream_event_bus.redis.from_url", lambda *args, **kwargs: client)
    return client


def make_bus() -> RedisStreamEventBus:
    return RedisStreamEventBus("redis://unused", "events", "dead-letters")


def make_event() -> DomainEvent:
    return DomainEvent(event_type="test.happened", tenant_id=DEFAULT_TENANT_ID)


def test_publishing_keeps_unread_events_and_bounds_only_the_dead_letter_copy(redis_client):
    bus = make_bus()
    event = make_event()
    # A domain stream must retain its backlog even beyond the dead-letter limit.
    backlog = {f"0-{number}": {"event": "old envelope"} for number in range(10_001)}
    redis_client.streams["events"] = dict(backlog)
    redis_client.streams["dead-letters"] = dict(backlog)

    message_id = asyncio.run(bus.publish(event))

    assert redis_client.streams["events"][message_id] == {
        "event_type": event.event_type,
        "event": event.to_json(),
    }
    assert len(redis_client.streams["events"]) == 10_002
    assert redis_client.streams["events"]["0-0"] == {"event": "old envelope"}

    asyncio.run(bus.publish_dead_letter("worker", "invalid envelope", "x" * 2000))

    dead_letters = redis_client.streams["dead-letters"]
    assert len(dead_letters) == 10_000
    assert "0-0" not in dead_letters
    assert list(dead_letters.values())[-1] == {
        "consumer": "worker",
        "event": "invalid envelope",
        "error": "x" * 1000,
    }


def test_reads_preserve_valid_and_poison_envelopes_for_the_consumer(redis_client):
    bus = make_bus()
    event = make_event()
    redis_client.streams["events"] = {
        "100-0": {"event": event.to_json()},
        "101-0": {"event": "broken JSON"},
        "102-0": {"event": event.to_json()},
    }

    messages = asyncio.run(bus.read_new_messages("audit", "worker", count=2, block_ms=50))

    assert messages[0].event == event
    assert messages[1].event is None
    assert messages[1].raw_data == "broken JSON"
    assert messages[1].message_id == "101-0"
    remaining = asyncio.run(bus.read_new_messages("audit", "worker"))
    assert [message.message_id for message in remaining] == ["102-0"]
    assert remaining[0].event == event


def test_deeply_nested_json_stays_poison_and_the_next_valid_event_is_delivered(redis_client):
    raw_data = "[" * 10_000 + "0" + "]" * 10_000
    event = make_event()
    redis_client.streams["events"] = {
        "100-0": {"event": raw_data},
        "101-0": {"event": event.to_json()},
    }

    messages = asyncio.run(make_bus().read_new_messages("audit", "worker"))

    assert len(messages) == 2
    assert messages[0].event is None
    assert messages[0].raw_data == raw_data
    assert messages[1].event == event
    assert messages[1].message_id == "101-0"


@pytest.mark.parametrize(
    "raw_data", ["null", "[]", "{}", '{"schema_version": "invalid"}', '{"schema_version": 1e999}']
)
def test_invalid_envelopes_remain_available_for_dead_letter_handling(raw_data):
    message = RedisStreamEventBus._to_received_message("100-0", {"event": raw_data})
    assert message.event is None
    assert message.raw_data == raw_data


def test_unexpected_parser_failures_are_not_mistaken_for_poison_messages(monkeypatch):
    def broken_parser(raw_data):
        raise RuntimeError("parser bug")

    monkeypatch.setattr(DomainEvent, "from_json", broken_parser)
    with pytest.raises(RuntimeError, match="parser bug"):
        RedisStreamEventBus._to_received_message("100-0", {"event": "{}"})


def test_claims_keep_valid_entries_and_skip_deleted_or_not_yet_idle_entries(redis_client):
    bus = make_bus()
    event = make_event()
    redis_client.streams["events"] = {
        "101-0": {"event": event.to_json()},
        "102-0": {"event": event.to_json()},
    }
    redis_client.pending["audit"] = {
        "100-0": {"consumer": "crashed", "time_since_delivered": 6000, "times_delivered": 1},
        "101-0": {"consumer": "crashed", "time_since_delivered": 6000, "times_delivered": 1},
        "102-0": {"consumer": "active", "time_since_delivered": 1000, "times_delivered": 1},
    }

    messages = asyncio.run(bus.claim_messages("audit", "worker", ["100-0", "101-0", "102-0"], 5000))

    assert [message.message_id for message in messages] == ["101-0"]
    assert messages[0].event == event
    assert redis_client.pending["audit"]["101-0"]["consumer"] == "worker"
    assert redis_client.pending["audit"]["101-0"]["times_delivered"] == 2
    assert redis_client.pending["audit"]["102-0"]["consumer"] == "active"
    assert asyncio.run(bus.claim_messages("audit", "worker", [], 5000)) == []


def test_trimming_protects_the_oldest_pending_entry_across_groups(redis_client):
    bus = make_bus()
    redis_client.streams["events"] = {
        message_id: {"event": "envelope"} for message_id in ["80-0", "89-0", "90-0", "150-0", "200-0"]
    }
    redis_client.groups = {
        "audit": {"last-delivered-id": "200-0", "lag": 0},
        "billing": {"last-delivered-id": "150-0", "lag": 4},
    }
    redis_client.pending["audit"] = {"90-0": {"consumer": "worker"}}

    assert asyncio.run(bus.trim_acknowledged()) == 2
    assert list(redis_client.streams["events"]) == ["90-0", "150-0", "200-0"]


@pytest.mark.parametrize("groups", [{}, {"audit": {"last-delivered-id": "100-0", "lag": None}}])
def test_uncertain_group_progress_preserves_existing_entries(redis_client, groups):
    redis_client.groups = groups
    redis_client.streams["events"] = {"90-0": {"event": "envelope"}}

    assert asyncio.run(make_bus().trim_acknowledged()) == 0
    assert redis_client.streams["events"] == {"90-0": {"event": "envelope"}}


def test_group_creation_is_idempotent_and_includes_preexisting_messages(redis_client):
    bus = make_bus()
    event = make_event()
    redis_client.streams["events"] = {"100-0": {"event": event.to_json()}}

    asyncio.run(bus.create_consumer_group("billing"))
    asyncio.run(bus.create_consumer_group("billing"))
    messages = asyncio.run(bus.read_new_messages("billing", "worker"))

    assert [message.event for message in messages] == [event]
    assert set(redis_client.groups) == {"audit", "billing"}


def test_expected_redis_response_errors_are_handled_without_hiding_other_failures(redis_client):
    bus = make_bus()
    redis_client.group_error = ResponseError("permission denied")
    with pytest.raises(ResponseError, match="permission denied"):
        asyncio.run(bus.create_consumer_group("billing"))

    del redis_client.streams["events"]
    assert asyncio.run(bus.stream_health()) == []
    redis_client.info_error = ResponseError("permission denied")
    with pytest.raises(ResponseError, match="permission denied"):
        asyncio.run(bus.stream_health())


def test_health_reports_provider_outages_and_exposes_programming_errors(redis_client):
    bus = make_bus()
    assert asyncio.run(bus.is_healthy()) is True
    redis_client.ping_error = ConnectionError("disconnected")
    assert asyncio.run(bus.is_healthy()) is False
    redis_client.ping_error = RuntimeError("programming bug")
    with pytest.raises(RuntimeError, match="programming bug"):
        asyncio.run(bus.is_healthy())

    redis_client.ping_error = None
    asyncio.run(bus.close())
    assert redis_client.closed is True
    assert asyncio.run(bus.is_healthy()) is False
