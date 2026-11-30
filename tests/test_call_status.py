"""
The call-lifecycle worker is the only owner of calls.status (gap G1).

Events can arrive twice or late, so every status move is checked first:
    queued < ringing < in_progress < forwarding < ended < finalized | failed
A status only moves forward; a duplicate or late event changes nothing.
"""

import asyncio
from uuid import uuid4

import pytest

from services.call_lifecycle import consumer as lifecycle_consumer
from services.call_lifecycle.call_status import can_move_to
from services.call_lifecycle.consumer import CallLifecycleConsumer
from shared.config import Settings
from shared.events import DomainEvent, EventType

LIVE_ORDER = ["queued", "ringing", "in_progress", "forwarding", "ended"]


# ----------------------------------------------------------------------
# can_move_to: the pure ordering rule
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "new"),
    [
        ("queued", "in_progress"),
        ("ringing", "in_progress"),
        ("in_progress", "forwarding"),
        ("in_progress", "ended"),
        ("forwarding", "ended"),
        ("ended", "finalized"),
        ("ended", "failed"),
        ("queued", "ended"),          # hung up before pick-up
    ],
)
def test_forward_moves_are_allowed(current, new):
    assert can_move_to(current, new) is True


@pytest.mark.parametrize("status", LIVE_ORDER + ["finalized", "failed"])
def test_same_status_again_is_refused(status):
    # A duplicate event must not touch the row again.
    assert can_move_to(status, status) is False


@pytest.mark.parametrize(
    ("current", "new"),
    [
        ("in_progress", "ringing"),
        ("forwarding", "in_progress"),
        ("ended", "in_progress"),     # late call.started after the hang-up
        ("ended", "forwarding"),      # late transfer report
    ],
)
def test_backward_moves_are_refused(current, new):
    assert can_move_to(current, new) is False


@pytest.mark.parametrize("finished", ["finalized", "failed"])
@pytest.mark.parametrize("new", LIVE_ORDER + ["finalized", "failed"])
def test_finished_call_never_changes(finished, new):
    assert can_move_to(finished, new) is False


def test_unknown_statuses_are_refused():
    assert can_move_to("on_hold", "in_progress") is False
    assert can_move_to("in_progress", "on_hold") is False


# ----------------------------------------------------------------------
# The lifecycle handlers use the rule on the locked row
# ----------------------------------------------------------------------


class FakeLifecycleRepository:
    """Stands in for services/call_lifecycle/repository.py: one call row in memory."""

    def __init__(self, status: str | None):
        self.call = None if status is None else {"id": uuid4(), "status": status}
        self.updates = []

    async def lock_call(self, connection, tenant_id, call_id):
        return self.call

    async def mark_call_in_progress(self, connection, tenant_id, call_id, started_at):
        self.updates.append("in_progress")

    async def mark_call_forwarding(self, connection, tenant_id, call_id):
        self.updates.append("forwarding")

    async def mark_call_ended(self, connection, tenant_id, call_id, ended_at, ended_reason):
        self.updates.append("ended")


def run_handler(monkeypatch, status: str | None, event_type: str, payload: dict) -> list[str]:
    fake = FakeLifecycleRepository(status)
    for name in ("lock_call", "mark_call_in_progress", "mark_call_forwarding", "mark_call_ended"):
        monkeypatch.setattr(lifecycle_consumer.repository, name, getattr(fake, name))
    worker = CallLifecycleConsumer(database=None, event_bus=None, settings=Settings())
    event = DomainEvent(event_type=event_type, tenant_id=str(uuid4()), call_id=str(uuid4()), payload=payload)
    asyncio.run(worker.handle_event(event, connection=None))
    return fake.updates


def test_call_started_moves_a_ringing_call_to_in_progress(monkeypatch):
    updates = run_handler(monkeypatch, "ringing", EventType.CALL_STARTED, {"started_at": "2024-01-01T10:00:00Z"})
    assert updates == ["in_progress"]


def test_duplicate_call_started_changes_nothing(monkeypatch):
    assert run_handler(monkeypatch, "in_progress", EventType.CALL_STARTED, {}) == []


def test_late_call_started_after_hang_up_changes_nothing(monkeypatch):
    assert run_handler(monkeypatch, "ended", EventType.CALL_STARTED, {}) == []


def test_call_ended_moves_a_live_call_to_ended(monkeypatch):
    assert run_handler(monkeypatch, "in_progress", EventType.CALL_ENDED, {"ended_reason": "x"}) == ["ended"]


def test_call_ended_never_reopens_a_finalized_call(monkeypatch):
    assert run_handler(monkeypatch, "finalized", EventType.CALL_ENDED, {}) == []


def test_forwarded_transfer_sets_forwarding(monkeypatch):
    assert run_handler(monkeypatch, "in_progress", EventType.CALL_TRANSFERRED, {"status": "forwarded"}) == [
        "forwarding"
    ]


def test_late_transfer_report_after_hang_up_changes_nothing(monkeypatch):
    assert run_handler(monkeypatch, "ended", EventType.CALL_TRANSFERRED, {"status": "forwarded"}) == []


def test_status_event_for_unknown_call_changes_nothing(monkeypatch):
    assert run_handler(monkeypatch, None, EventType.CALL_STARTED, {}) == []


def test_lifecycle_no_longer_listens_to_tool_events():
    # The tool count comes from tool_invocations at finalization; tool events were only logged.
    assert EventType.TOOL_SUCCEEDED not in CallLifecycleConsumer.interested_event_types
    assert EventType.TOOL_FAILED not in CallLifecycleConsumer.interested_event_types
