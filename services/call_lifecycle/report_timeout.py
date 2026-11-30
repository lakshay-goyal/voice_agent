"""Decide report timeouts and describe late material without changing billed duration."""

from datetime import datetime

from services.call_lifecycle.call_status import STATUS_ENDED, STATUS_FAILED, STATUS_FINALIZED


def duration_from_ended_facts(started_at: datetime | None, ended_at: datetime | None) -> int:
    """Use hang-up facts when a report never arrives; incomplete facts count as zero."""
    if started_at is None or ended_at is None:
        return 0
    return max(0, round((ended_at - started_at).total_seconds()))


def may_finalize_from_ended_facts(call_status: str, has_report: bool) -> bool:
    return call_status == STATUS_ENDED and not has_report


def is_late_report(call_status: str) -> bool:
    return call_status in {STATUS_FINALIZED, STATUS_FAILED}


def build_report_enriched_payload(call_report_id: str, previous_status: str, report_payload: dict) -> dict:
    return {
        "call_report_id": call_report_id,
        "previous_status": previous_status,
        "summary_present": bool(report_payload.get("summary")),
        "recording_present": bool(report_payload.get("recording_url")),
    }


def duration_drift_seconds(stored: int | None, reported: int | None) -> int | None:
    return None if reported is None else abs(reported - (stored or 0))
