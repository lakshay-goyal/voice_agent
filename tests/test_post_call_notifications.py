"""Tests for which notifications the post-call processor asks for (workflow step 26)."""

from dataclasses import replace
from uuid import uuid4

from services.post_call_processor.call_context import FinishedCall
from services.post_call_processor.notifications import plan_notifications

SUPPORT_EMAIL = "support@acme.example"


def finished_call(**overrides) -> FinishedCall:
    call = FinishedCall(
        call_id="call-1",
        outcome="completed",
        ended_reason="customer-ended-call",
        duration_seconds=60,
        provider_summary=None,
        transcript=None,
        recording_url=None,
        agent_config_id=None,
        customer_id=uuid4(),
        customer_name="Alice",
        customer_email="alice@example.com",
        customer_phone="+15550000001",
        customer_opted_out=False,
        dialed_by_post_call_callback=False,
    )
    return replace(call, **overrides)


def templates_of(planned) -> list[str]:
    return [notification.template for notification in planned]


def test_resolved_call_sends_the_summary_by_email():
    planned = plan_notifications(finished_call(), "resolved", "We found your order.", SUPPORT_EMAIL)
    assert templates_of(planned) == ["call_summary"]
    assert planned[0].channel == "email"
    assert planned[0].recipient == "alice@example.com"
    assert "We found your order." in planned[0].message.body


def test_customer_without_email_gets_an_sms():
    planned = plan_notifications(finished_call(customer_email=None), "unresolved", "Summary", SUPPORT_EMAIL)
    assert templates_of(planned) == ["call_summary_sms"]
    assert planned[0].recipient == "+15550000001"


def test_unreachable_customer_gets_nothing():
    call = finished_call(customer_email=None, customer_phone=None)
    assert plan_notifications(call, "callback_scheduled", "Summary", SUPPORT_EMAIL) == []


def test_failed_call_alerts_support_only():
    planned = plan_notifications(finished_call(outcome="failed"), "failed", "Summary", SUPPORT_EMAIL)
    assert templates_of(planned) == ["call_failed_alert"]
    assert planned[0].recipient == SUPPORT_EMAIL


def test_transferred_call_notes_support_and_sends_the_summary():
    planned = plan_notifications(
        finished_call(outcome="transferred"), "transferred", "Wants a refund.", SUPPORT_EMAIL
    )
    assert templates_of(planned) == ["transferred_call_note", "call_summary"]
    assert planned[0].recipient == SUPPORT_EMAIL
    assert "Wants a refund." in planned[0].message.body


def test_failed_call_that_will_be_redialed_alerts_nobody():
    call = finished_call(outcome="failed", ended_reason="customer-did-not-answer")
    assert plan_notifications(call, "failed", "Summary", SUPPORT_EMAIL, redial_expected=True) == []
