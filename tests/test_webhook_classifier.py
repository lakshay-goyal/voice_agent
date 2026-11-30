"""Tests for the "Request type?" diamond and the pure webhook envelope helpers."""

import pytest

from services.api_service.webhooks import classifier
from services.api_service.webhooks.call_envelope import (
    build_call_report_payload,
    transfer_status_for_ended_reason,
)
from services.api_service.webhooks.tool_envelope import build_error_results, parse_arguments, read_tool_calls


def test_tool_calls_go_to_the_tool_envelope():
    assert classifier.classify_message_type("tool-calls") == classifier.TOOL_ENVELOPE


@pytest.mark.parametrize("message_type", ["assistant-request", "transfer-destination-request"])
def test_live_lookups(message_type):
    assert classifier.classify_message_type(message_type) == classifier.LIVE_LOOKUP


@pytest.mark.parametrize(
    "message_type",
    ["status-update", "end-of-call-report", "transcript", "conversation-update", "brand-new-type", None],
)
def test_everything_else_is_a_call_envelope(message_type):
    assert classifier.classify_message_type(message_type) == classifier.CALL_ENVELOPE


def test_tool_arguments_can_be_a_json_string_or_dict():
    assert parse_arguments('{"order_id": "ORD-1"}') == {"order_id": "ORD-1"}
    assert parse_arguments({"a": 1}) == {"a": 1}
    assert parse_arguments("not json") == {}
    assert parse_arguments("[1, 2]") == {}
    assert parse_arguments(None) == {}


def test_read_tool_calls_skips_entries_without_id():
    message = {
        "toolCallList": [
            {
                "id": "tc-1",
                "type": "function",
                "function": {"name": "lookup_order", "arguments": {"order_id": "X"}},
            },
            {"type": "function", "function": {"name": "no_id"}},
        ]
    }
    requests = read_tool_calls(message)
    assert len(requests) == 1
    assert requests[0].provider_tool_call_id == "tc-1"
    assert requests[0].tool_name == "lookup_order"
    assert requests[0].arguments == {"order_id": "X"}


def test_error_results_answer_every_tool_call():
    requests = read_tool_calls(
        {"toolCallList": [{"id": "a", "function": {"name": "x"}}, {"id": "b", "function": {}}]}
    )
    assert build_error_results(requests, "nope") == {
        "results": [{"toolCallId": "a", "error": "nope"}, {"toolCallId": "b", "error": "nope"}]
    }


def test_call_report_payload_reads_top_level_and_nested_fields():
    message = {
        "type": "end-of-call-report",
        "call": {"id": "sim-1"},
        "endedReason": "customer-ended-call",
        "durationSeconds": 42.7,
        "analysis": {"summary": "short"},
        "messages": [
            {"role": "system", "message": "prompt"},
            {"role": "bot", "message": "Hello", "time": 1_700_000_000_000},
            {"role": "user", "message": ""},
        ],
    }
    payload = build_call_report_payload(message)
    assert payload["provider_call_id"] == "sim-1"
    assert payload["duration_seconds"] == 42
    assert payload["summary"] == "short"
    assert [m["role"] for m in payload["messages"]] == ["assistant"]


def test_transfer_status_from_ended_reason():
    assert transfer_status_for_ended_reason("assistant-forwarded-call") == "forwarded"
    assert transfer_status_for_ended_reason("customer-ended-call") == "failed"
    assert transfer_status_for_ended_reason(None) == "failed"
