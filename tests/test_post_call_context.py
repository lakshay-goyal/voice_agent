"""Tests for turning database rows into the post-call processor's plain objects."""

from datetime import datetime, timezone
from uuid import uuid4

from services.post_call_processor.analysis import ConversationLine
from services.post_call_processor.call_context import (
    build_call_facts,
    build_conversation_lines,
    build_finished_call,
    callback_booked_during_call,
    messages_for_archive,
)


def call_row(**overrides) -> dict:
    row = {
        "id": uuid4(),
        "status": "finalized",
        "ended_reason": "customer-ended-call",
        "duration_seconds": 42,
        "summary": None,
        "transcript": "AI: Hi\nUser: Hello",
        "recording_url": None,
        "agent_config_id": None,
        "customer_id": uuid4(),
        "customer_name": "Alice",
        "customer_email": None,
        "customer_phone": None,
        "customer_phone_number": "+15550000001",
        "customer_do_not_call": False,
        "customer_consent_status": "granted",
        "call_job_reason": None,
        "direction": "inbound",
        "call_job_redial_number": None,
        "ended_at": None,
    }
    row.update(overrides)
    return row


def test_finished_call_takes_outcome_from_the_event():
    finished_call = build_finished_call(call_row(), {"outcome": "transferred"})
    assert finished_call.outcome == "transferred"
    assert finished_call.customer_phone == "+15550000001"  # customer's phone when the call has none
    assert finished_call.customer_opted_out is False
    assert finished_call.dialed_by_post_call_callback is False


def test_finished_call_without_outcome_falls_back_to_status():
    assert build_finished_call(call_row(status="failed"), {}).outcome == "failed"
    assert build_finished_call(call_row(), {}).outcome == "completed"


def test_revoked_consent_or_do_not_call_means_opted_out():
    assert build_finished_call(call_row(customer_consent_status="revoked"), {}).customer_opted_out is True
    assert build_finished_call(call_row(customer_do_not_call=True), {}).customer_opted_out is True


def test_call_dialed_by_our_own_callback_is_recognised():
    row = call_row(call_job_reason="Post-call callback: unresolved support call")
    assert build_finished_call(row, {}).dialed_by_post_call_callback is True
    # The schedule_callback TOOL uses "Callback: ..." - that is not ours.
    tool_job_row = call_row(call_job_reason="Callback: wants news")
    assert build_finished_call(tool_job_row, {}).dialed_by_post_call_callback is False


def test_saved_messages_win_over_the_transcript():
    rows = [{"role": "user", "content": "Saved line", "spoken_at": None}]
    assert build_conversation_lines(rows, "User: transcript line") == (
        ConversationLine("user", "Saved line"),
    )
    assert build_conversation_lines([], "User: transcript line") == (
        ConversationLine("user", "transcript line"),
    )


def test_messages_for_archive_use_iso_dates():
    spoken_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    messages = messages_for_archive([{"role": "assistant", "content": "Hi", "spoken_at": spoken_at}])
    assert messages == [{"role": "assistant", "content": "Hi", "spoken_at": "2026-01-02T03:04:05+00:00"}]


def test_tool_rows_become_facts():
    tool_rows = [
        {"tool_name": "schedule_callback", "status": "succeeded"},
        {"tool_name": "create_support_ticket", "status": "failed"},
    ]
    assert callback_booked_during_call(tool_rows) is True
    assert callback_booked_during_call([{"tool_name": "schedule_callback", "status": "failed"}]) is False

    call_facts = build_call_facts(build_finished_call(call_row(), {}), (), tool_rows)
    assert call_facts.tool_names == ("schedule_callback", "create_support_ticket")
    assert call_facts.callback_booked is True
    assert call_facts.ticket_created is False  # the ticket tool failed
