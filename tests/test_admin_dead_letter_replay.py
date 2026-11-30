"""Unit tests for dead-letter replay (no database: the repository functions are replaced by fakes)."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from services.api_service.admin import repository, service
from shared.events import DomainEvent

EVENT = DomainEvent(event_type="call.ended", tenant_id="00000000-0000-0000-0000-000000000001")


class FakeDatabase:
    @asynccontextmanager
    async def transaction(self):
        yield "transaction-connection"


class FakeEventBus:
    def __init__(self):
        self.published = []

    async def publish(self, event):
        self.published.append(event)
        return "1-0"


def install_fakes(monkeypatch, dead_letter: dict, outbox_row_exists: bool = True) -> list:
    calls = []

    async def get_dead_letter(database, dead_letter_id):
        return dead_letter

    async def reset_quarantined_outbox_event(connection, event_id):
        calls.append(("reset", connection, event_id))
        return outbox_row_exists

    async def mark_dead_letter_replayed(connection, dead_letter_id):
        calls.append(("mark", connection, dead_letter_id))
        return {"replayed_at": "now"}

    monkeypatch.setattr(repository, "get_dead_letter", get_dead_letter)
    monkeypatch.setattr(repository, "reset_quarantined_outbox_event", reset_quarantined_outbox_event)
    monkeypatch.setattr(repository, "mark_dead_letter_replayed", mark_dead_letter_replayed)
    return calls


def test_poison_outbox_row_is_reset_not_published(monkeypatch):
    dead_letter = {
        "consumer_name": "outbox-relay",
        "event_id": EVENT.event_id,
        "envelope": EVENT.model_dump(mode="json"),
    }
    calls = install_fakes(monkeypatch, dead_letter)
    event_bus = FakeEventBus()

    result = asyncio.run(service.replay_dead_letter(FakeDatabase(), event_bus, 7))

    assert result["replay_method"] == "outbox_reset"
    assert event_bus.published == []
    # Both writes used the same transaction connection.
    assert calls == [
        ("reset", "transaction-connection", EVENT.event_id),
        ("mark", "transaction-connection", 7),
    ]


def test_missing_outbox_row_is_reported(monkeypatch):
    dead_letter = {
        "consumer_name": "outbox-relay",
        "event_id": EVENT.event_id,
        "envelope": EVENT.model_dump(mode="json"),
    }
    install_fakes(monkeypatch, dead_letter, outbox_row_exists=False)
    with pytest.raises(service.OutboxRowMissingError):
        asyncio.run(service.replay_dead_letter(FakeDatabase(), FakeEventBus(), 7))


def test_consumer_failure_is_republished(monkeypatch):
    dead_letter = {
        "consumer_name": "call-lifecycle",
        "event_id": EVENT.event_id,
        "envelope": EVENT.model_dump(mode="json"),
    }
    install_fakes(monkeypatch, dead_letter)
    event_bus = FakeEventBus()

    result = asyncio.run(service.replay_dead_letter(FakeDatabase(), event_bus, 8))

    assert result["replay_method"] == "republished"
    assert [event.event_id for event in event_bus.published] == [EVENT.event_id]


def test_broken_envelope_raises_invalid_envelope_error(monkeypatch):
    dead_letter = {"consumer_name": "call-lifecycle", "event_id": None, "envelope": {"payload": "not a dict"}}
    install_fakes(monkeypatch, dead_letter)
    with pytest.raises(service.InvalidDeadLetterEnvelopeError):
        asyncio.run(service.replay_dead_letter(FakeDatabase(), FakeEventBus(), 9))
