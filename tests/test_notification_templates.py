"""Tests for the notification texts of the call lifecycle."""

from services.call_lifecycle.notification_templates import (
    call_failed_alert_message,
    call_summary_message,
    human_handoff_message,
)


def test_call_summary_contains_name_and_summary():
    message = call_summary_message("Alice", "We fixed your router.", 90)
    assert "Alice" in message.body
    assert "We fixed your router." in message.body
    assert "90 seconds" in message.body
    assert message.subject


def test_call_summary_handles_missing_values():
    message = call_summary_message(None, None, None)
    assert "Hi there" in message.body


def test_failed_alert_mentions_reason_in_subject():
    message = call_failed_alert_message("call-1", "Bob", "+15551234567", "customer-busy")
    assert "customer-busy" in message.subject
    assert "call-1" in message.body
    assert "+15551234567" in message.body


def test_human_handoff_includes_customer_details():
    message = human_handoff_message("call-2", "Carol", "+15550001111", "wants a manager")
    assert "Carol" in message.subject
    assert "+15550001111" in message.body
    assert "wants a manager" in message.body
