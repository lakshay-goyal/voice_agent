"""Post-call payload contracts and archive eligibility; no Docker."""

import os
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")


def test_tp01_follow_up_payloads():
    from services.post_call_processor.follow_ups import (
        build_artifacts_requested_payload,
        needs_artifacts,
        build_analysis_requested_payload,
        build_post_processed_payload,
    )

    assert build_artifacts_requested_payload("http://x/r.wav", True) == {
        "recording_url": "http://x/r.wav",
        "has_transcript": True,
    }
    assert not needs_artifacts(None, False)
    assert needs_artifacts(None, True)
    assert needs_artifacts("u", False)
    assert build_analysis_requested_payload("completed", None, "  ") == {
        "outcome": "completed",
        "ended_reason": None,
        "provider_summary": None,
    }
    result = build_post_processed_payload("refund", "resolved", "S", True, False, None)
    assert result == {
        "intent": "refund",
        "resolution_status": "resolved",
        "summary": "S",
        "crm_update_requested": True,
        "notification_requested": False,
        "callback_call_job_id": None,
    }


def test_tp02_crm_payload_serializes_customer_id():
    from services.post_call_processor.follow_ups import build_crm_update_requested_payload

    customer_id = uuid4()
    assert build_crm_update_requested_payload(customer_id, "refund", "unresolved", "S") == {
        "customer_id": str(customer_id),
        "intent": "refund",
        "resolution_status": "unresolved",
        "summary": "S",
    }
