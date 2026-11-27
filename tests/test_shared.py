"""Unit tests for the shared building blocks (no database needed)."""

from services.api_service.dependencies import _secrets_match
from shared.events.domain_event import DomainEvent
from shared.events.event_types import EventType
from shared.security.redaction import mask_pii, redact_secrets


def test_redact_secrets_hides_secret_values_in_nested_data():
    data = {"apiKey": "abc", "nested": [{"password": "p"}], "name": "Bob"}
    assert redact_secrets(data) == {"apiKey": "***", "nested": [{"password": "***"}], "name": "Bob"}


def test_mask_pii_masks_email_phone_and_card():
    masked = mask_pii({"text": "mail bob@example.com, call +15551234567, card 4111 1111 1111 1111"})
    assert "bob@example.com" not in masked["text"]
    assert "+15551234567" not in masked["text"]
    assert "****-****-****-1111" in masked["text"]


def test_follow_up_event_keeps_correlation_and_sets_causation():
    first = DomainEvent(event_type=EventType.CALL_ENDED, call_id="call-1", source_service="api")
    second = first.create_follow_up(EventType.CALL_FINALIZED, {"outcome": "completed"}, "call-lifecycle")
    assert second.correlation_id == first.correlation_id
    assert second.causation_id == first.event_id
    assert second.call_id == "call-1"
    assert second.event_id != first.event_id


def test_event_survives_json_round_trip():
    event = DomainEvent(event_type=EventType.TOOL_SUCCEEDED, payload={"result": {"ok": True}})
    assert DomainEvent.from_json(event.to_json()) == event


def test_secret_check_fails_closed_when_secret_is_not_configured():
    assert _secrets_match("anything", "") is False
    assert _secrets_match("", "") is False
    assert _secrets_match("right", "right") is True
    assert _secrets_match("wrong", "right") is False
