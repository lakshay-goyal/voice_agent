"""Tests for the transcript artifact document + its deterministic storage key."""

import json

from services.post_call_processor.artifacts.archiver import transcript_storage_key
from services.post_call_processor.artifacts.transcript_document import (
    build_transcript_document,
    encode_transcript_document,
)
from services.post_call_processor.notification_templates import (
    SMS_SUMMARY_MAX_CHARACTERS,
    call_summary_sms_message,
)


def test_transcript_key_is_tenant_scoped_and_deterministic():
    key = transcript_storage_key("t1", "c1")
    assert key == "tenants/t1/calls/c1/transcript.json"
    assert transcript_storage_key("t1", "c1") == key


def test_transcript_document_has_messages_in_order():
    document = build_transcript_document(
        "c1",
        "t1",
        "full text",
        "summary",
        "customer-ended-call",
        [
            {"role": "assistant", "content": "Hi"},
            {"role": None, "content": None, "spoken_at": "2024-01-01T00:00:00Z"},
        ],
    )
    assert document["messages"][0] == {"position": 0, "role": "assistant", "content": "Hi", "spoken_at": None}
    assert document["messages"][1]["role"] == "unknown"
    assert document["messages"][1]["content"] == ""


def test_encoding_is_deterministic_json():
    document = build_transcript_document("c1", "t1", None, None, None, [])
    first = encode_transcript_document(document)
    second = encode_transcript_document(dict(reversed(list(document.items()))))
    assert first == second
    assert json.loads(first)["transcript"] == ""


def test_sms_summary_is_short():
    message = call_summary_sms_message("Alice", "x" * 1000)
    assert len(message.body) <= SMS_SUMMARY_MAX_CHARACTERS
    assert message.body.startswith("Hi Alice")
