"""Tests for the 'did this call succeed?' rule (docs/CONTRACTS.md)."""

from datetime import datetime, timezone

import pytest

from services.call_lifecycle.outcome import decide_call_outcome, parse_timestamp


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


def test_parse_timestamp_accepts_iso_with_z():
    assert parse_timestamp("2024-01-01T10:00:00Z") == datetime(2024, 1, 1, 10, tzinfo=timezone.utc)


def test_parse_timestamp_accepts_milliseconds():
    assert parse_timestamp(0) == datetime(1970, 1, 1, tzinfo=timezone.utc)


def test_parse_timestamp_empty_is_none():
    assert parse_timestamp(None) is None
    assert parse_timestamp("") is None
