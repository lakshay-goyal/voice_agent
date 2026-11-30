"""Prove report timeout decisions and unchanged status guards; no Docker needed."""

import os
from datetime import datetime, timedelta, timezone

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from importlib import import_module
from services.call_lifecycle.outcome import should_finalize
from services.call_lifecycle.call_status import can_move_to


def test_tp01_duration_from_ended_facts():
    rules = import_module("services.call_lifecycle.report_timeout")
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for seconds, expected in [(95, 95), (12.6, 13), (-10, 0)]:
        assert rules.duration_from_ended_facts(start, start + timedelta(seconds=seconds)) == expected
    assert rules.duration_from_ended_facts(None, start) == 0
    assert rules.duration_from_ended_facts(start, None) == 0


def test_tp02_only_ended_without_report_can_finalize():
    rules = import_module("services.call_lifecycle.report_timeout")
    assert rules.may_finalize_from_ended_facts("ended", False)
    assert not rules.may_finalize_from_ended_facts("ended", True)
    for status in ["finalized", "failed", "in_progress", "forwarding"]:
        assert not rules.may_finalize_from_ended_facts(status, False)


def test_tp03_only_terminal_calls_have_late_reports():
    rules = import_module("services.call_lifecycle.report_timeout")
    for status in ["finalized", "failed", "ended", "forwarding", "in_progress", "queued"]:
        assert rules.is_late_report(status) == (status in {"finalized", "failed"})


def test_tp04_enrichment_payload_describes_report_material():
    rules = import_module("services.call_lifecycle.report_timeout")
    assert rules.build_report_enriched_payload(
        "r-1", "finalized", {"summary": "Order late", "recording_url": "http://x/r.wav"}
    ) == {
        "call_report_id": "r-1",
        "previous_status": "finalized",
        "summary_present": True,
        "recording_present": True,
    }
    assert rules.build_report_enriched_payload("r-1", "failed", {"summary": ""}) == {
        "call_report_id": "r-1",
        "previous_status": "failed",
        "summary_present": False,
        "recording_present": False,
    }


def test_tp05_existing_status_guards_stay_unchanged():
    assert should_finalize("ended", "call.report.missing")
    assert not should_finalize("finalized", "call.report.missing")
    assert not should_finalize("failed", "call.report.missing")
    assert can_move_to("forwarding", "ended")
    assert not can_move_to("finalized", "ended")


def test_tp06_duration_drift_keeps_billed_zero_for_null():
    rules = import_module("services.call_lifecycle.report_timeout")
    for stored, reported, expected in [
        (95, 120, 25),
        (120, 95, 25),
        (95, 95, 0),
        (None, 120, 120),
        (95, None, None),
    ]:
        assert rules.duration_drift_seconds(stored, reported) == expected
