"""Tests for the 'did this call succeed?' rule (docs/CONTRACTS.md)."""

from datetime import datetime, timezone

import pytest

from services.call_lifecycle.outcome import decide_call_outcome, parse_timestamp, should_finalize


@pytest.mark.parametrize(
    "ended_reason",
    ["customer-did-not-answer", "customer-busy", "voicemail", "error", "pipeline-error"],
)
def test_known_failure_reasons_are_failed(ended_reason):
    assert decide_call_outcome(ended_reason, 120) == "failed"


def test_reason_starting_with_error_is_failed():
    assert decide_call_outcome("error-vapi-timeout", 30) == "failed"


def test_zero_duration_is_failed():
    assert decide_call_outcome("customer-ended-call", 0) == "failed"


def test_normal_call_is_completed():
    assert decide_call_outcome("customer-ended-call", 95) == "completed"


def test_forwarded_call_is_transferred():
    assert decide_call_outcome("assistant-forwarded-call", 42) == "transferred"


def test_forwarded_call_is_transferred_even_with_zero_duration():
    assert decide_call_outcome("assistant-forwarded-call", 0) == "transferred"


def test_missing_reason_and_duration_is_completed():
    assert decide_call_outcome(None, None) == "completed"


def test_unknown_duration_is_failed_only_without_a_conversation():
    assert decide_call_outcome("customer-ended-call", None, had_conversation=True) == "completed"
    assert decide_call_outcome("customer-ended-call", None, had_conversation=False) == "failed"
    assert decide_call_outcome("assistant-forwarded-call", None, had_conversation=False) == "transferred"
    # A known duration does not need the hint.
    assert decide_call_outcome("customer-ended-call", 95, had_conversation=False) == "completed"
    assert decide_call_outcome("customer-ended-call", 0, had_conversation=True) == "failed"


@pytest.mark.parametrize("value", ["not-a-date", "2026-13-45T10:00:00Z", 10**30, float("nan"), {}, []])
def test_parse_timestamp_unreadable_is_none(value):
    assert parse_timestamp(value) is None


def test_parse_timestamp_accepts_iso_with_z():
    assert parse_timestamp("2024-01-01T10:00:00Z") == datetime(2024, 1, 1, 10, tzinfo=timezone.utc)


def test_parse_timestamp_accepts_milliseconds():
    assert parse_timestamp(0) == datetime(1970, 1, 1, tzinfo=timezone.utc)


def test_parse_timestamp_empty_is_none():
    assert parse_timestamp(None) is None
    assert parse_timestamp("") is None


# ----------------------------------------------------------------------
# should_finalize: a call is finalized exactly once
# ----------------------------------------------------------------------


@pytest.mark.parametrize("call_status", ["queued", "ringing", "in_progress", "forwarding", "ended"])
@pytest.mark.parametrize("event_type", ["call.report.received", "call.failed"])
def test_live_or_ended_call_can_be_finalized(call_status, event_type):
    assert should_finalize(call_status, event_type) is True


@pytest.mark.parametrize("event_type", ["call.report.received", "call.failed"])
def test_finalized_call_is_never_finalized_again(event_type):
    assert should_finalize("finalized", event_type) is False


def test_failed_row_still_waits_for_call_failed():
    # The dispatcher / reconciler mark the row 'failed' in the same transaction as call.failed.
    assert should_finalize("failed", "call.failed") is True


def test_late_report_for_failed_call_is_ignored():
    assert should_finalize("failed", "call.report.received") is False
