"""Prove provider status contracts using local transports; no Docker needed."""

import os
from datetime import datetime, timezone
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.call_dispatcher.voice_providers import base


def test_t10_tp01_provider_timestamps():
    parse = base.parse_provider_timestamp
    assert parse("2026-11-30T10:01:35.000Z") == datetime(2026, 11, 30, 10, 1, 35, tzinfo=timezone.utc)
    assert parse("2026-11-30T10:01:35+02:00").utcoffset().total_seconds() == 7200
    assert parse("2026-11-30T10:01:35").tzinfo == timezone.utc
    assert all(parse(v) is None for v in [None, "", "garbage", 123])


def test_t10_tp02_malformed_status_is_unavailable():
    for body in [
        [],
        "bad",
        {"status": "ended"},
        {"id": 5},
        {"id": "a", "status": 7},
        {"id": "a", "status": None},
    ]:
        with pytest.raises(base.VoiceProviderUnavailableError):
            base.provider_call_status_from_body(body)
    assert base.provider_call_status_from_body({"id": "a"}).status == "unknown"
    assert base.provider_call_status_from_body({"id": "a", "endedReason": 3}).ended_reason is None
