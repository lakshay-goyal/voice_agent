"""
Unit tests for the call envelope: how call webhooks become events.

  status-update "in-progress" -> call.started           (once per call, status NOT written here)
  status-update "ended"       -> call.ended             (once per call, only the hang-up facts)
  end-of-call-report          -> call.report.received   (the full report + its call_reports id)

The call status itself is moved by the call-lifecycle worker, so the API must not
write in_progress / forwarding / ended. The SQL, the inbox and the outbox are
replaced by small fakes, so no database is needed.
"""

import asyncio
from datetime import datetime, timezone
from uuid import uuid4

from services.api_service.webhooks import call_envelope
from services.api_service.webhooks.call_envelope import (
    CallEnvelopeProcessor,
    build_call_ended_payload,
    build_call_report_payload,
    build_call_started_payload,
    iso_to_datetime,
)
from shared.events import EventType

TENANT_ID = uuid4()
CUSTOMER_ID = uuid4()
CALL = {
    "id": uuid4(),
    "provider_call_id": "vapi-123",
    "direction": "inbound",
    "customer_id": CUSTOMER_ID,
    "customer_phone": "+15551234567",
    "started_at": None,
    "status": "ringing",
}


def pick_up_message(timestamp: int = 1_700_000_000_000) -> dict:
    return {
        "type": "status-update",
        "status": "in-progress",
        "timestamp": timestamp,
        "call": {"id": "vapi-123"},
    }


def hang_up_message() -> dict:
    return {
        "type": "status-update",
        "status": "ended",
        "endedReason": "customer-ended-call",
        "timestamp": 1_700_000_000_000,
        "call": {"id": "vapi-123"},
    }


def report_message() -> dict:
    return {
        "type": "end-of-call-report",
        "call": {"id": "vapi-123"},
        "endedReason": "customer-ended-call",
        "startedAt": "2024-01-01T10:00:00Z",
        "endedAt": "2024-01-01T10:02:00Z",
        "durationSeconds": 120.4,
        "summary": "Asked about shipping.",
        "transcript": "AI: Hi\nUser: Hello",
        "recordingUrl": "http://sim/recordings/vapi-123.wav",
        "messages": [
            {"role": "system", "message": "You are a helpful agent"},  # dropped
            {"role": "bot", "message": "Hi", "time": 1_700_000_000_000},
            {"role": "user", "message": "Hello"},
        ],
    }


# ----------------------------------------------------------------------
# Pure payload builders
# ----------------------------------------------------------------------


def test_call_started_payload_keeps_the_contract_shape():
    started_at = datetime(2023, 11, 14, 22, 13, 20, tzinfo=timezone.utc)

    payload = build_call_started_payload(CALL, started_at)

    assert payload == {
        "provider_call_id": "vapi-123",
        "direction": "inbound",
        "customer_id": str(CUSTOMER_ID),
        "customer_phone": "+15551234567",
        "started_at": "2023-11-14T22:13:20+00:00",
    }


def test_call_started_payload_without_customer():
    payload = build_call_started_payload(
        {**CALL, "customer_id": None}, datetime(2024, 1, 1, tzinfo=timezone.utc)
    )

    assert payload["customer_id"] is None


def test_call_ended_payload_has_only_the_hang_up_facts():
    ended_at = datetime(2024, 1, 1, 10, 2, tzinfo=timezone.utc)

    payload = build_call_ended_payload(hang_up_message(), ended_at)

    assert payload == {
        "provider_call_id": "vapi-123",
        "ended_reason": "customer-ended-call",
        "ended_at": "2024-01-01T10:02:00+00:00",
    }


def test_call_ended_payload_without_reason():
    message = hang_up_message()
    del message["endedReason"]

    payload = build_call_ended_payload(message, datetime(2024, 1, 1, tzinfo=timezone.utc))

    assert payload["ended_reason"] is None


def test_report_payload_reads_the_report_fields():
    payload = build_call_report_payload(report_message())

    assert payload["provider_call_id"] == "vapi-123"
    assert payload["ended_reason"] == "customer-ended-call"
    assert payload["duration_seconds"] == 120
    assert payload["summary"] == "Asked about shipping."
    assert payload["recording_url"].endswith("vapi-123.wav")
    assert [message["role"] for message in payload["messages"]] == ["assistant", "user"]
    assert payload["messages"][0]["spoken_at"] is not None


def test_report_payload_reads_real_vapi_nested_fields():
    message = {
        "call": {"id": "vapi-123"},
        "analysis": {"summary": "Nested summary"},
        "artifact": {"transcript": "Nested transcript", "recordingUrl": "http://x/r.wav", "messages": []},
    }

    payload = build_call_report_payload(message)

    assert payload["summary"] == "Nested summary"
    assert payload["transcript"] == "Nested transcript"
    assert payload["recording_url"] == "http://x/r.wav"
    assert payload["duration_seconds"] == 0


def test_iso_to_datetime():
    assert iso_to_datetime("2024-01-01T10:00:00Z") == datetime(2024, 1, 1, 10, tzinfo=timezone.utc)
    assert iso_to_datetime("2024-01-01T10:00:00").tzinfo is not None
    assert iso_to_datetime(None) is None
    assert iso_to_datetime("") is None
    assert iso_to_datetime("not a date") is None


# ----------------------------------------------------------------------
# CallEnvelopeProcessor with fake SQL / outbox
# ----------------------------------------------------------------------


class Recorder:
    """Remembers the events saved to the (fake) outbox and the keys saved to the (fake) inbox."""

    def __init__(self):
        self.events = []
        self.inbox_keys = set()
        self.ringing_calls = []

    async def save_event(self, connection, event):
        self.events.append(event)

    async def save_to_inbox(self, connection, provider_event_key, message_type, raw_payload, tenant_id):
        """Like the real inbox: True the first time a key is seen, False after that."""
        if provider_event_key in self.inbox_keys:
            return False
        self.inbox_keys.add(provider_event_key)
        return True

    async def mark_call_ringing(self, connection, tenant_id, call_id):
        self.ringing_calls.append(call_id)


def install_fakes(monkeypatch, report_id=None) -> Recorder:
    recorder = Recorder()

    async def fake_insert_call_report(connection, tenant_id, call_id, **fields):
        return report_id

    async def fake_complete_transfer(*args, **kwargs):
        return None

    monkeypatch.setattr(call_envelope.repository, "insert_call_report", fake_insert_call_report)
    monkeypatch.setattr(call_envelope.repository, "mark_call_ringing", recorder.mark_call_ringing)
    monkeypatch.setattr(call_envelope.transfer_service, "complete_transfer", fake_complete_transfer)
    monkeypatch.setattr(call_envelope, "save_event_to_outbox", recorder.save_event)
    monkeypatch.setattr(call_envelope, "save_to_inbox", recorder.save_to_inbox)
    return recorder


def process(message: dict) -> None:
    processor = CallEnvelopeProcessor("api")
    asyncio.run(processor.process(connection=None, tenant_id=TENANT_ID, call=CALL, message=message))


def test_api_no_longer_writes_live_statuses():
    """The call-lifecycle worker owns in_progress / forwarding / ended (gap G1)."""
    for removed in ("mark_call_in_progress", "mark_call_forwarding", "mark_call_ended"):
        assert not hasattr(call_envelope.repository, removed)


def test_ringing_is_recorded_without_an_event(monkeypatch):
    recorder = install_fakes(monkeypatch)

    process({"type": "status-update", "status": "ringing", "timestamp": 1, "call": {"id": "vapi-123"}})

    assert recorder.ringing_calls == [CALL["id"]]
    assert recorder.events == []


def test_pick_up_emits_call_started_from_the_existing_row(monkeypatch):
    recorder = install_fakes(monkeypatch)

    process(pick_up_message(timestamp=1_700_000_000_000))

    assert [event.event_type for event in recorder.events] == [EventType.CALL_STARTED]
    event = recorder.events[0]
    assert event.tenant_id == str(TENANT_ID)
    assert event.call_id == str(CALL["id"])
    assert event.payload["started_at"] == "2023-11-14T22:13:20+00:00"
    assert event.payload["direction"] == "inbound"


def test_second_pick_up_with_another_timestamp_emits_nothing(monkeypatch):
    # The webhook dedupe key contains the timestamp, so only the per-call marker stops this one.
    recorder = install_fakes(monkeypatch)

    process(pick_up_message(timestamp=1_700_000_000_000))
    process(pick_up_message(timestamp=1_700_000_005_000))

    assert [event.event_type for event in recorder.events] == [EventType.CALL_STARTED]


def test_hang_up_emits_call_ended(monkeypatch):
    recorder = install_fakes(monkeypatch)

    process(hang_up_message())

    assert [event.event_type for event in recorder.events] == [EventType.CALL_ENDED]
    event = recorder.events[0]
    assert event.tenant_id == str(TENANT_ID)
    assert event.call_id == str(CALL["id"])
    assert event.payload["ended_reason"] == "customer-ended-call"


def test_second_hang_up_emits_nothing(monkeypatch):
    recorder = install_fakes(monkeypatch)

    process(hang_up_message())
    late = hang_up_message()
    late["timestamp"] += 3_000
    process(late)

    assert [event.event_type for event in recorder.events] == [EventType.CALL_ENDED]


def test_markers_are_per_call_and_per_event_type(monkeypatch):
    recorder = install_fakes(monkeypatch)

    process(pick_up_message())
    process(hang_up_message())

    assert recorder.inbox_keys == {
        f"call-event:{CALL['id']}:call.started",
        f"call-event:{CALL['id']}:call.ended",
    }


def test_report_emits_call_report_received_with_its_id(monkeypatch):
    report_id = uuid4()
    recorder = install_fakes(monkeypatch, report_id=report_id)

    process(report_message())

    assert [event.event_type for event in recorder.events] == [EventType.CALL_REPORT_RECEIVED]
    payload = recorder.events[0].payload
    assert payload["call_report_id"] == str(report_id)
    assert payload["summary"] == "Asked about shipping."


def test_duplicate_report_emits_nothing(monkeypatch):
    recorder = install_fakes(monkeypatch, report_id=None)  # row already existed

    process(report_message())

    assert recorder.events == []
