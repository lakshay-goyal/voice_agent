"""
Pure helper functions for the call lifecycle (no database, easy to unit test).

The most important one is `decide_call_outcome`, the business rule from
docs/CONTRACTS.md that says whether a finished call counts as "completed",
"failed" or "transferred" (handed over to a human). `should_finalize` is the
guard that makes sure a call is finalized only once.
"""

from datetime import datetime, timezone

from shared.events import EventType

from services.call_lifecycle.call_status import STATUS_FAILED, STATUS_FINALIZED

OUTCOME_COMPLETED = "completed"
OUTCOME_FAILED = "failed"
OUTCOME_TRANSFERRED = "transferred"

# Vapi's ended reason when the assistant forwarded the caller to a human.
TRANSFERRED_ENDED_REASON = "assistant-forwarded-call"

# Ended reasons that mean "we never really talked to the customer".
FAILED_ENDED_REASONS = {
    "customer-did-not-answer",
    "customer-busy",
    "voicemail",
    "error",
    "pipeline-error",
}


def decide_call_outcome(
    ended_reason: str | None, duration_seconds: int | float | None, had_conversation: bool = True
) -> str:
    """
    Return "transferred", "failed" or "completed" for a finished call.

    A call was transferred when Vapi says the assistant forwarded it.
    A call failed when the reason is a known failure reason, when the reason
    starts with "error" (e.g. "error-vapi-timeout"), or when it lasted 0 seconds.

    `duration_seconds` None means "unknown", which is not 0: then `had_conversation`
    decides (did the call start, or was anything said?).
    """
    reason = (ended_reason or "").strip().lower()

    # Checked first: a forwarded call is a success for the AI, even if short.
    if reason == TRANSFERRED_ENDED_REASON:
        return OUTCOME_TRANSFERRED
    if reason in FAILED_ENDED_REASONS:
        return OUTCOME_FAILED
    if reason.startswith("error"):
        return OUTCOME_FAILED
    if duration_seconds is None and not had_conversation:
        return OUTCOME_FAILED
    if duration_seconds == 0:
        return OUTCOME_FAILED
    return OUTCOME_COMPLETED


def should_finalize(call_status: str | None, event_type: str) -> bool:
    """
    May this event still finalize the call (emit call.finalized)?

    'finalized' is the end, always. 'failed' is special: the dispatcher and the
    reconciler mark the row 'failed' in the SAME transaction that emits call.failed,
    so for call.failed a 'failed' row is still waiting to be finalized. For any
    other event (the end-of-call report) a 'failed' call is already finished.
    """
    if call_status == STATUS_FINALIZED:
        return False
    if call_status == STATUS_FAILED:
        return event_type == EventType.CALL_FAILED
    return True


def parse_timestamp(value: object) -> datetime | None:
    """
    Turn an ISO string ("2024-01-01T10:00:00Z") or a millisecond epoch number
    into a timezone-aware datetime. Returns None for empty and for unreadable values.

    WHY: events travel as JSON, so dates arrive as text or numbers, but the
    database wants real datetime objects. An unreadable date never becomes readable
    by retrying, so it counts as unknown instead of sending the whole report to the
    dead letter.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):  # the last two: a number far outside the calendar
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
