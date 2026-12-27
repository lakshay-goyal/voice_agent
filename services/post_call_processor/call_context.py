"""
Turns database rows into the small, plain objects the post-call steps work with.

WHY: the steps (analysis, callback decision, notifications) should not know about
asyncpg records or column names. These builders are pure functions, so they are
unit tested with plain dicts (tests/test_post_call_context.py).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from services.post_call_processor.analysis.base import (
    OUTCOME_COMPLETED,
    OUTCOME_FAILED,
    CallFacts,
    ConversationLine,
)
from services.post_call_processor.analysis.summary import lines_from_transcript

SCHEDULE_CALLBACK_TOOL = "schedule_callback"
CREATE_TICKET_TOOL = "create_support_ticket"
TOOL_STATUS_SUCCEEDED = "succeeded"
CONSENT_REVOKED = "revoked"

# Reason text of the jobs WE schedule. A call dialed by such a job never gets another
# automatic callback (stops an endless "unresolved -> callback -> unresolved" loop).
POST_CALL_CALLBACK_REASON_PREFIX = "Post-call callback"


@dataclass(frozen=True)
class FinishedCall:
    """One finished call with everything the post-call steps need."""

    call_id: str
    outcome: str  # completed | failed | transferred (from call.finalized)
    ended_reason: str | None
    duration_seconds: int | None
    provider_summary: str | None
    transcript: str | None
    recording_url: str | None
    agent_config_id: Any  # UUID or None
    customer_id: Any  # UUID or None
    customer_name: str | None
    customer_email: str | None
    customer_phone: str | None
    customer_opted_out: bool  # do-not-call or consent revoked
    dialed_by_post_call_callback: bool
    direction: str | None = None  # inbound | outbound
    call_job_redial_number: int | None = (
        None  # None = not dialed by a call job; 0 = original job, 1 = first redial ...
    )
    ended_at: datetime | None = None


def build_finished_call(call_row: Mapping[str, Any], finalized_payload: Mapping[str, Any]) -> FinishedCall:
    """Combine the locked calls row (see repository.lock_finished_call) and the call.finalized payload."""
    outcome = finalized_payload.get("outcome")
    if not outcome:
        # Older events: fall back to the call status.
        outcome = OUTCOME_FAILED if call_row["status"] == "failed" else OUTCOME_COMPLETED

    job_reason = call_row["call_job_reason"] or ""
    return FinishedCall(
        call_id=str(call_row["id"]),
        outcome=outcome,
        ended_reason=call_row["ended_reason"] or finalized_payload.get("ended_reason"),
        duration_seconds=call_row["duration_seconds"],
        provider_summary=call_row["summary"],
        transcript=call_row["transcript"],
        recording_url=call_row["recording_url"],
        agent_config_id=call_row["agent_config_id"],
        customer_id=call_row["customer_id"],
        customer_name=call_row["customer_name"],
        customer_email=call_row["customer_email"],
        customer_phone=call_row["customer_phone"] or call_row["customer_phone_number"],
        customer_opted_out=bool(call_row["customer_do_not_call"])
        or call_row["customer_consent_status"] == CONSENT_REVOKED,
        dialed_by_post_call_callback=job_reason.startswith(POST_CALL_CALLBACK_REASON_PREFIX),
        direction=call_row["direction"],
        call_job_redial_number=call_row["call_job_redial_number"],
        ended_at=call_row["ended_at"],
    )


def build_conversation_lines(
    message_rows: list[Mapping[str, Any]], transcript: str | None
) -> tuple[ConversationLine, ...]:
    """The saved conversation lines; the plain-text transcript only when no lines were saved."""
    if not message_rows:
        return lines_from_transcript(transcript)
    return tuple(ConversationLine(role=row["role"], content=row["content"] or "") for row in message_rows)


def messages_for_archive(message_rows: list[Mapping[str, Any]]) -> list[dict]:
    """The message dicts the transcript document expects (dates as ISO text, like the webhook payload)."""
    messages = []
    for row in message_rows:
        spoken_at = row["spoken_at"]
        messages.append(
            {
                "role": row["role"],
                "content": row["content"],
                "spoken_at": spoken_at.isoformat() if spoken_at else None,
            }
        )
    return messages


def callback_booked_during_call(tool_rows: list[Mapping[str, Any]]) -> bool:
    """True when the schedule_callback tool succeeded during the call (a callback already exists)."""
    return _tool_succeeded(tool_rows, SCHEDULE_CALLBACK_TOOL)


def build_call_facts(
    finished_call: FinishedCall,
    lines: tuple[ConversationLine, ...],
    tool_rows: list[Mapping[str, Any]],
) -> CallFacts:
    """The facts handed to the CallAnalyzer (no customer contact details on purpose)."""
    return CallFacts(
        outcome=finished_call.outcome,
        ended_reason=finished_call.ended_reason,
        provider_summary=finished_call.provider_summary,
        lines=lines,
        tool_names=tuple(row["tool_name"] for row in tool_rows),
        callback_booked=callback_booked_during_call(tool_rows),
        ticket_created=_tool_succeeded(tool_rows, CREATE_TICKET_TOOL),
    )


def _tool_succeeded(tool_rows: list[Mapping[str, Any]], tool_name: str) -> bool:
    return any(row["tool_name"] == tool_name and row["status"] == TOOL_STATUS_SUCCEEDED for row in tool_rows)
