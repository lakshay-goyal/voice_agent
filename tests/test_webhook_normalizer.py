"""Webhook direction and timestamp-independent identity; no Docker needed."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.api_service.webhooks.normalizer import build_dedupe_key, read_call_info


def message(kind="status-update", **fields):
    return {"type": kind, "call": {"id": "provider-call", "type": "inboundPhoneCall"}, **fields}


def test_tp01_web_call_is_inbound():
    assert read_call_info({"call": {"id": "web", "type": "webCall"}}).direction == "inbound"


def test_tp02_phone_call_directions():
    for kind, direction in (("inboundPhoneCall", "inbound"), ("outboundPhoneCall", "outbound")):
        assert read_call_info({"call": {"type": kind}}).direction == direction


@pytest.mark.parametrize("kind", [None, "someFutureCall"])
def test_tp03_unknown_type_warns_without_customer_phone(kind, caplog):
    call = {"id": "unknown-call", "customer": {"number": "+15551234567"}}
    if kind is not None:
        call["type"] = kind
    with caplog.at_level("WARNING"):
        assert read_call_info({"call": call}).direction == "inbound"
    records = [record for record in caplog.records if record.levelname == "WARNING"]
    assert records
    assert any(record.provider_call_id == "unknown-call" and record.call_type == kind for record in records)
    assert "+15551234567" not in str([record.__dict__ for record in records])


def test_tp04_retried_status_has_one_key():
    first = message(status="in-progress", timestamp=1000)
    assert build_dedupe_key(first) == "provider-call:status-update:in-progress"
    assert build_dedupe_key(first) == build_dedupe_key({**first, "timestamp": 2000})


def test_tp05_status_and_call_identity_are_distinct():
    first = message(status="ringing")
    assert build_dedupe_key(first) != build_dedupe_key(message(status="ended"))
    assert build_dedupe_key(first) != build_dedupe_key({**first, "call": {"id": "other"}})


def test_tp06_lookup_and_report_keys_ignore_timestamp():
    for kind in ("assistant-request", "end-of-call-report"):
        first = message(kind, timestamp=1000)
        assert build_dedupe_key(first) == f"provider-call:{kind}"
        assert build_dedupe_key(first) == build_dedupe_key({**first, "timestamp": 2000})
    first = message("transfer-destination-request", timestamp=1000, reason="help")
    assert ":sha256:" in build_dedupe_key(first)
    assert build_dedupe_key(first) == build_dedupe_key({**first, "timestamp": 2000})
    assert build_dedupe_key(first) != build_dedupe_key({**first, "reason": "different"})


def test_tp07_transcript_content_and_key_order():
    first = message("transcript", transcript="hello", timestamp=1000)
    assert build_dedupe_key(first) != build_dedupe_key({**first, "transcript": "goodbye"})
    assert build_dedupe_key(first) == build_dedupe_key({**first, "timestamp": 2000})
    assert build_dedupe_key(first) == build_dedupe_key(dict(reversed(list(first.items()))))


@pytest.mark.parametrize("status", [None, "", "missing"])
def test_tp08_empty_status_uses_content_key(status):
    first = message(endedReason="one")
    if status != "missing":
        first["status"] = status
    key = build_dedupe_key(first)
    assert key != build_dedupe_key({**first, "endedReason": "two"})
    assert "None" not in key
    assert not key.endswith("status-update:")


@pytest.mark.parametrize(
    "kind",
    [
        "status-update",
        "assistant-request",
        "end-of-call-report",
        "transcript",
        "transfer-destination-request",
    ],
)
def test_tp09_key_never_contains_raw_timestamp(kind):
    assert "1732000000123" not in build_dedupe_key(message(kind, status="ringing", timestamp=1732000000123))


def test_tp10_absent_timestamp_has_same_key():
    first = message("transcript", transcript="hello")
    assert build_dedupe_key(first) == build_dedupe_key({**first, "timestamp": 1000})


@pytest.mark.parametrize("status", [1, True, []])
def test_tp21_non_string_status_uses_content_hash(status):
    first = message(status=status, endedReason="one", timestamp=1000)
    assert ":sha256:" in build_dedupe_key(first)
    assert build_dedupe_key(first) == build_dedupe_key({**first, "timestamp": 2000})
    assert build_dedupe_key(first) != build_dedupe_key({**first, "endedReason": "two"})


@pytest.mark.parametrize("kind", [[], {}])
def test_tp22_non_string_call_type_is_unknown(kind, caplog):
    with caplog.at_level("WARNING"):
        assert read_call_info({"call": {"id": "malformed", "type": kind}}).direction == "inbound"
    assert any(record.levelname == "WARNING" and record.call_type == kind for record in caplog.records)
