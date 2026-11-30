"""
CallFinalizer - the last step of every call ("Finalize / emit" in the diagram).

It is used by two handlers (call.report.received and call.failed), so it lives in
its own class instead of being copy-pasted (DRY + single responsibility).

Finalizing means, in the SAME transaction:
    1. set the final call status ('finalized' or 'failed')
    2. mark the call job (if any) as completed
    3. emit call.finalized

Follow-ups (summary to the customer, alert to support, archiving the transcript
and recording) are NOT done here: the post-call processor reacts to call.finalized.
"""

import asyncpg

from shared.config import Settings
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.call_lifecycle import repository
from services.call_lifecycle.call_status import STATUS_FAILED, STATUS_FINALIZED
from services.call_lifecycle.metrics import CALL_LIFECYCLE_CALLS_FINALIZED
from services.call_lifecycle.outcome import OUTCOME_FAILED, should_finalize

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class CallFinalizer:
    """Complete a locked call and record the event that starts downstream work."""

    def __init__(self, settings: Settings):
        self.settings = settings

    async def finalize(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        call: asyncpg.Record,
        outcome: str,
        ended_reason: str | None,
        mark_job_completed: bool = True,
    ) -> None:
        """Finalize one call. `call` must be the row read with repository.lock_call."""
        tenant_id = event.tenant_id
        call_id = str(call["id"])

        # Guard: never finalize twice (e.g. a late call.failed after the report).
        if not should_finalize(call["status"], event.event_type):
            logger.info(
                "call already finalized, skipping", extra={"call_id": call_id, "status": call["status"]}
            )
            return

        with tracer.start_as_current_span("call_lifecycle.finalize") as span:
            span.set_attribute("call.id", call_id)
            span.set_attribute("call.outcome", outcome)

            final_status = STATUS_FAILED if outcome == OUTCOME_FAILED else STATUS_FINALIZED
            await repository.set_final_call_status(connection, tenant_id, call_id, final_status, ended_reason)

            if mark_job_completed and call["call_job_id"] is not None:
                await repository.mark_call_job_completed(connection, tenant_id, call["call_job_id"])

            tool_call_count = await repository.count_tool_invocations(connection, tenant_id, call_id)

            finalized_event = event.create_follow_up(
                EventType.CALL_FINALIZED,
                {
                    "customer_id": str(call["customer_id"]) if call["customer_id"] else None,
                    # The workflow engine needs the job to decide about a no-answer redial.
                    "call_job_id": str(call["call_job_id"]) if call["call_job_id"] else None,
                    "direction": call["direction"],
                    "outcome": outcome,
                    "duration_seconds": call["duration_seconds"] or 0,
                    "ended_reason": ended_reason or call["ended_reason"],
                    "summary": call["summary"],
                    "tool_call_count": tool_call_count,
                },
                self.settings.service_name,
            )
            await save_event_to_outbox(connection, finalized_event)

        CALL_LIFECYCLE_CALLS_FINALIZED.labels(outcome).inc()
        logger.info(
            "call finalized",
            extra={
                "tenant_id": tenant_id,
                "call_id": call_id,
                "outcome": outcome,
                "tool_calls": tool_call_count,
            },
        )
