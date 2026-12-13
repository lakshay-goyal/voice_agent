"""
Automatic callback for an unresolved call (after-call step A14).

The decision is a pure function (unit tested in tests/test_post_call_callbacks.py).
Scheduling goes through the APPLICATION SCHEDULING INTERFACE
(`shared/scheduling/call_scheduler.py::schedule_call_job`): it saves the call job
and `call_job.scheduled` in our transaction; the task-queue service ("Cloud Tasks")
then delivers "dial job X" to the dispatcher at the right time.

Never together with the workflow engine's no-answer REDIAL:
    redial   -> only calls whose outcome is "failed" (nobody picked up)
    callback -> only calls whose outcome is "completed" (we talked, but it is not solved)
A call has exactly one outcome, so at most one of the two can fire.

Safety:
    - idempotency key "callback:<call_id>": a retried event never books a second job
    - not when the schedule_callback tool already booked one during the call
    - not for do-not-call / revoked-consent customers (the dispatcher checks again)
    - not when this call was itself dialed by a post-call callback (no endless loop)
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import asyncpg

from shared.events import DomainEvent
from shared.scheduling import CallJobRequest, schedule_call_job

from services.post_call_processor.analysis.base import OUTCOME_COMPLETED, OUTCOME_FAILED
from services.post_call_processor.call_context import POST_CALL_CALLBACK_REASON_PREFIX, FinishedCall

# Decision texts (also the metric label).
CALLBACK_SCHEDULED = "scheduled"
SKIPPED_NOT_NEEDED = "skipped_not_needed"
SKIPPED_NOT_COMPLETED = "skipped_not_completed"
SKIPPED_NO_CUSTOMER = "skipped_no_customer"
SKIPPED_NO_PHONE = "skipped_no_phone"
SKIPPED_OPTED_OUT = "skipped_opted_out"
SKIPPED_ALREADY_BOOKED = "skipped_already_booked"
SKIPPED_FOLLOW_UP_LIMIT = "skipped_follow_up_limit"


@dataclass(frozen=True)
class CallbackDecision:
    """Explain whether an unresolved call should receive an automatic callback."""

    should_schedule: bool
    reason: str  # one of the texts above


def decide_callback(
    finished_call: FinishedCall, needs_callback: bool, callback_already_booked: bool
) -> CallbackDecision:
    """Should we book one automatic callback for this call? Checks run from cheapest to most specific."""
    if not needs_callback:
        return CallbackDecision(False, SKIPPED_NOT_NEEDED)
    if finished_call.outcome != OUTCOME_COMPLETED:
        return CallbackDecision(False, SKIPPED_NOT_COMPLETED)  # failed calls belong to the redial workflow
    if finished_call.customer_id is None:
        return CallbackDecision(False, SKIPPED_NO_CUSTOMER)
    if not finished_call.customer_phone:
        return CallbackDecision(False, SKIPPED_NO_PHONE)
    if finished_call.customer_opted_out:
        return CallbackDecision(False, SKIPPED_OPTED_OUT)
    if callback_already_booked:
        return CallbackDecision(False, SKIPPED_ALREADY_BOOKED)
    if finished_call.dialed_by_post_call_callback:
        return CallbackDecision(False, SKIPPED_FOLLOW_UP_LIMIT)
    return CallbackDecision(True, CALLBACK_SCHEDULED)


# Same list as services/workflow_engine/redial_workflows.py (NO_ANSWER_ENDED_REASONS):
# Vapi ended reasons that mean "the phone was not picked up by a person".
NO_ANSWER_ENDED_REASONS = {"customer-did-not-answer", "customer-busy", "voicemail"}
OUTBOUND_DIRECTION = "outbound"


def no_answer_redial_expected(finished_call: FinishedCall, max_no_answer_redials: int) -> bool:
    """
    Will the workflow engine dial this customer again by itself (no-answer redial)?

    Mirrors the redial rules: outbound call of a call job, nobody picked up, redials
    left, customer not opted out. Used so support is NOT alerted for every unanswered
    attempt while the system itself is still redialing (that was up to three
    "please follow up" e-mails per customer, and support calling the customer at the
    same time as the redial). The alert still goes out when the last attempt fails.
    """
    reason = (finished_call.ended_reason or "").strip().lower()
    return (
        finished_call.outcome == OUTCOME_FAILED
        and finished_call.direction == OUTBOUND_DIRECTION
        and reason in NO_ANSWER_ENDED_REASONS
        and finished_call.customer_id is not None
        and not finished_call.customer_opted_out
        and finished_call.call_job_redial_number is not None
        and finished_call.call_job_redial_number < max_no_answer_redials
    )


def build_callback_idempotency_key(call_id: str) -> str:
    """One finished call can create at most one automatic callback job."""
    return f"callback:{call_id}"


def build_callback_reason(intent: str) -> str:
    """Starts with POST_CALL_CALLBACK_REASON_PREFIX, so the next call knows it was a callback."""
    return f"{POST_CALL_CALLBACK_REASON_PREFIX}: unresolved {intent} call"


async def schedule_callback(
    event: DomainEvent,
    connection: asyncpg.Connection,
    finished_call: FinishedCall,
    intent: str,
    delay_seconds: int,
    source_service: str,
) -> str:
    """Book the callback job (job row + call_job.scheduled in this transaction). Returns the job id."""
    job = await schedule_call_job(
        connection,
        CallJobRequest(
            tenant_id=event.tenant_id,
            customer_id=finished_call.customer_id,
            reason=build_callback_reason(intent),
            source_service=source_service,
            agent_config_id=finished_call.agent_config_id,
            scheduled_at=datetime.now(timezone.utc) + timedelta(seconds=max(delay_seconds, 0)),
            idempotency_key=build_callback_idempotency_key(finished_call.call_id),
            correlation_id=event.correlation_id,
            causation_id=event.event_id,
        ),
    )
    return str(job["id"])
