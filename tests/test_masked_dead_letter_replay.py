"""Prove masked consumer and relay dead letters replay under original ids; no Docker needed."""

import asyncio
import os
from contextlib import asynccontextmanager

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.api_service.admin import repository, service
from shared.events import base_consumer
from shared.events.domain_event import DomainEvent

TENANT = "00000000-0000-0000-0000-000000000001"


class FakeDatabase:
    """Expose a transaction boundary for the replay reset."""

    @asynccontextmanager
    async def transaction(self):
        yield self


class FakeEventBus:
    """Keep replayed envelopes for identity assertions."""

    def __init__(self):
        self.published = []

    async def publish(self, event):
        self.published.append(event)
        return "2-0"


def replay_setup(monkeypatch, consumer):
    event = DomainEvent(
        event_type="notification.requested", tenant_id=TENANT, payload={"recipient": "bob@example.com"}
    )
    envelope = base_consumer.mask_dead_letter_envelope(event.model_dump(mode="json"))
    state = {"reset_event_id": None, "replayed": False}

    async def get_dead_letter(database, dead_letter_id):
        return {"consumer_name": consumer, "event_id": event.event_id, "envelope": envelope}

    async def reset(connection, event_id):
        state["reset_event_id"] = event_id
        return True

    async def mark(connection, dead_letter_id):
        state["replayed"] = True
        return {"replayed_at": "now"}

    monkeypatch.setattr(repository, "get_dead_letter", get_dead_letter)
    monkeypatch.setattr(repository, "reset_quarantined_outbox_event", reset)
    monkeypatch.setattr(repository, "mark_dead_letter_replayed", mark)
    return event, state, FakeEventBus()


def test_tp21_consumer_replay_republishes_masked_event_with_original_identity(monkeypatch):
    event, state, bus = replay_setup(monkeypatch, "notification")
    result = asyncio.run(service.replay_dead_letter(FakeDatabase(), bus, 1))
    assert result["replay_method"] == "republished" and result["event_id"] == event.event_id
    assert len(bus.published) == 1 and state["replayed"]
    assert bus.published[0].event_id == event.event_id and bus.published[0].tenant_id == TENANT
    assert bus.published[0].payload["recipient"] == "b***@example.com"


def test_tp22_relay_replay_resets_raw_event_id_column(monkeypatch):
    event, state, bus = replay_setup(monkeypatch, "outbox-relay")
    result = asyncio.run(service.replay_dead_letter(FakeDatabase(), bus, 1))
    assert result["replay_method"] == "outbox_reset" and result["event_id"] == event.event_id
    assert state["reset_event_id"] == event.event_id and state["replayed"]
    assert bus.published == []
