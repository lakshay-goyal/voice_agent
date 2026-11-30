"""
No-answer redial workflow: call.finalized -> maybe a new call job a bit later.

WHY (review finding F17): an outbound call that nobody answered used to be the
end of the story - the customer never got the reminder/update. Now, when an
OUTBOUND call FAILED because the customer did not pick up (no answer, busy,
voicemail), we schedule ONE more call job through the application scheduling
interface (`schedule_call_job`), until `settings.max_no_answer_redials` is reached.

    original job (redial_number 0) -> no answer
        -> redial #1 (redial_of_job_id = original, scheduled now + 1 x delay) -> no answer
        -> redial #2 (redial_of_job_id = original, scheduled now + 2 x delay) -> no answer
        -> stop (2 = MAX_NO_ANSWER_REDIALS)

Safety:
    - idempotency key "redial:<call_id>": one finished call can create at most one redial,
      even if call.finalized is delivered twice
    - the job is looked up IN THE EVENT'S TENANT (never trust an id from a payload alone)
    - do-not-call customers are skipped here; the call dispatcher checks again before dialing
    - dial failures (ended_reason "error" ...) are NOT redialed here: the dispatcher's
      own retry logic owns those
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import asyncpg

from shared.events import DomainEvent
from shared.scheduling import CallJobRequest, schedule_call_job
from shared.telemetry import get_logger, get_tracer

from services.workflow_engine import repository
from services.workflow_engine.metrics import WORKFLOW_CALL_JOBS_SCHEDULED
from services.workflow_engine.payload_parsing import parse_uuid_or_none
from services.workflow_engine.workflow_context import WorkflowContext

logger = get_logger(__name__)
tracer = get_tracer(__name__)

# Vapi ended reasons that mean "the phone was not picked up by a person".
NO_ANSWER_ENDED_REASONS = {"customer-did-not-answer", "customer-busy", "voicemail"}
OUTBOUND_DIRECTION = "outbound"
FAILED_OUTCOME = "failed"

# Outcome texts (also the metric label)
OUTCOME_REDIAL_SCHEDULED = "redial_scheduled"
OUTCOME_NOT_NO_ANSWER = "skipped_not_no_answer"
OUTCOME_MAX_REDIALS = "skipped_max_redials"
OUTCOME_NO_JOB = "skipped_no_job"
OUTCOME_UNKNOWN_CUSTOMER = "skipped_unknown_customer"
OUTCOME_DO_NOT_CALL = "skipped_do_not_call"


# ----------------------------------------------------------------------
# Pure decision logic (no database) - unit tested in tests/test_redial_policy.py
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class RedialDecision:
    """Explain whether to retry an unanswered call, which attempt, and after what delay."""

    should_redial: bool
    outcome: str  # OUTCOME_* text explaining the decision
    next_redial_number: int = 0  # redial_number of the new job
    delay_seconds: int = 0  # how long from now until the new job is due


def is_no_answer_failure(direction: str | None, outcome: str | None, ended_reason: str | None) -> bool:
    """An outbound call that failed because nobody (or a voicemail) picked up."""
    reason = (ended_reason or "").strip().lower()
    return direction == OUTBOUND_DIRECTION and outcome == FAILED_OUTCOME and reason in NO_ANSWER_ENDED_REASONS


def decide_redial(
    direction: str | None,
    outcome: str | None,
    ended_reason: str | None,
    current_redial_number: int,
    max_redials: int,
    base_delay_seconds: int,
) -> RedialDecision:
    """
    Should this finished call get another try, and when?

    The delay grows with every redial (1 x delay, 2 x delay, ...) so we do not
    ring the same customer again and again within a few minutes.
    """
    if not is_no_answer_failure(direction, outcome, ended_reason):
        return RedialDecision(should_redial=False, outcome=OUTCOME_NOT_NO_ANSWER)
    if current_redial_number >= max_redials:
        return RedialDecision(should_redial=False, outcome=OUTCOME_MAX_REDIALS)

    next_redial_number = current_redial_number + 1
    return RedialDecision(
        should_redial=True,
        outcome=OUTCOME_REDIAL_SCHEDULED,
        next_redial_number=next_redial_number,
        delay_seconds=max(base_delay_seconds, 0) * next_redial_number,
    )


def build_redial_idempotency_key(call_id: str) -> str:
    """One finished call can create at most one redial job."""
    return f"redial:{call_id}"


def find_root_job_id(job_id: UUID, redial_of_job_id: UUID | None) -> UUID:
    """Every redial points at the ORIGINAL job, so the whole chain is easy to list."""
    return redial_of_job_id or job_id


# ----------------------------------------------------------------------
# Handler (signature: event, connection, context -> outcome text)
# ----------------------------------------------------------------------
async def handle_call_finalized(
    event: DomainEvent, connection: asyncpg.Connection, context: WorkflowContext
) -> str:
    payload = event.payload
    direction = payload.get("direction")
    call_outcome = payload.get("outcome")
    ended_reason = payload.get("ended_reason")

    # Cheap check first: most finalized calls are not no-answers, no database read needed.
    if not is_no_answer_failure(direction, call_outcome, ended_reason):
        return OUTCOME_NOT_NO_ANSWER

    call_job_id = parse_uuid_or_none(payload.get("call_job_id"))
    if call_job_id is None or event.call_id is None:
        logger.info(
            "no-answer call without a call job, nothing to redial",
            extra={"event_id": event.event_id, "tenant_id": event.tenant_id},
        )
        return OUTCOME_NO_JOB

    job = await repository.find_call_job(connection, event.tenant_id, call_job_id)
    if job is None:
        logger.warning(
            "call.finalized names a call job that is not in this tenant, skipping",
            extra={"event_id": event.event_id, "tenant_id": event.tenant_id},
        )
        return OUTCOME_NO_JOB

    decision = decide_redial(
        direction,
        call_outcome,
        ended_reason,
        current_redial_number=job["redial_number"],
        max_redials=context.settings.max_no_answer_redials,
        base_delay_seconds=context.settings.no_answer_redial_delay_seconds,
    )
    if not decision.should_redial:
        logger.info(
            "no-answer call reached the redial limit",
            extra={
                "tenant_id": event.tenant_id,
                "call_id": event.call_id,
                "call_job_id": str(job["id"]),
                "redial_number": job["redial_number"],
            },
        )
        return decision.outcome

    blocked_outcome = await _customer_blocks_redial(connection, event, job)
    if blocked_outcome is not None:
        return blocked_outcome

    await _schedule_redial_job(connection, event, context, job, decision)
    return OUTCOME_REDIAL_SCHEDULED


async def _customer_blocks_redial(
    connection: asyncpg.Connection, event: DomainEvent, job: asyncpg.Record
) -> str | None:
    """Returns the skip outcome when the customer is unknown or on the do-not-call list, else None."""
    customer = await repository.find_customer(connection, event.tenant_id, job["customer_id"])
    if customer is None:
        return OUTCOME_UNKNOWN_CUSTOMER
    if customer["do_not_call"]:
        logger.info(
            "customer is on the do-not-call list, no redial",
            extra={"tenant_id": event.tenant_id, "call_id": event.call_id},
        )
        return OUTCOME_DO_NOT_CALL
    return None


async def _schedule_redial_job(
    connection: asyncpg.Connection,
    event: DomainEvent,
    context: WorkflowContext,
    job: asyncpg.Record,
    decision: RedialDecision,
) -> None:
    """Create the redial job (a copy of the original job, due after the back-off delay)."""
    root_job_id = find_root_job_id(job["id"], job["redial_of_job_id"])
    scheduled_at = datetime.now(timezone.utc) + timedelta(seconds=decision.delay_seconds)

    with tracer.start_as_current_span("workflow.redial.schedule_call") as span:
        span.set_attribute("call.id", event.call_id)
        span.set_attribute("call_job.redial_number", decision.next_redial_number)
        new_job = await schedule_call_job(
            connection,
            CallJobRequest(
                tenant_id=event.tenant_id,
                customer_id=job["customer_id"],
                reason=job["reason"],
                source_service=context.source_service,
                agent_config_id=job["agent_config_id"],
                scheduled_at=scheduled_at,
                campaign_id=job["campaign_id"],
                idempotency_key=build_redial_idempotency_key(event.call_id),
                correlation_id=event.correlation_id,
                causation_id=event.event_id,
                redial_of_job_id=root_job_id,
                redial_number=decision.next_redial_number,
            ),
        )
        span.set_attribute("call_job.id", str(new_job["id"]))

    WORKFLOW_CALL_JOBS_SCHEDULED.labels(workflow="redial").inc()
    logger.info(
        "no-answer redial scheduled",
        extra={
            "tenant_id": event.tenant_id,
            "call_id": event.call_id,
            "call_job_id": str(new_job["id"]),
            "redial_of_job_id": str(root_job_id),
            "redial_number": decision.next_redial_number,
            "delay_seconds": decision.delay_seconds,
        },
    )
