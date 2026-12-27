"""
CallLifecycleConsumer - keeps the `calls` table in sync with what happens on the phone
(diagram box "Call Lifecycle Manager - State / finalization").

    call.received            -> check the call row exists (just log)
    call.started             -> status in_progress
    call.transfer_requested  -> just counted + logged (the API already saved the transfer;
                                the live heads-up to support is sent by the post-call processor)
    call.transferred         -> status forwarding (the caller is with a human now)
    call.ended               -> status ended (the customer hung up; we wait for the report)
    call.report.received     -> FINALIZE, or enrich terminal calls without re-billing
    call.report.missing      -> FINALIZE an ended call from stored hang-up facts
    call.failed              -> FINALIZE with outcome failed

This worker is the ONLY owner of the call status moves in_progress, forwarding,
ended and finalized / failed (owner's workflow: "Call Lifecycle Manager updates the
call status"). The API only records webhooks and emits the events. Events can come
late or twice, so every move is checked with call_status.can_move_to() on the
locked row: a status never moves backwards and a duplicate changes nothing.

The call is finalized from its report or, after the report timeout, its stored
hang-up facts. A report without a call.ended before it also counts as the end.
The tool count for call.finalized is read from `tool_invocations`, so tool events
are not needed here.

Everything after finalization (summary to the customer, alerts to support,
archiving transcript and recording) is done by the post-call processor.

Transfer details (destination, status, timestamps) are kept by the API in
`call_transfers`; this worker only moves the call's own status.

Every read and write is scoped by the event's tenant_id. The base class
already gives us idempotency, retries, dead-letter, tracing and metrics.
"""

import asyncpg

from shared.config import Settings
from shared.database.connection import Database
from shared.events import BaseEventConsumer, DomainEvent, EventBus, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger

from services.call_lifecycle import repository
from services.call_lifecycle.call_status import (
    STATUS_ENDED,
    STATUS_FORWARDING,
    STATUS_IN_PROGRESS,
    can_move_to,
)
from services.call_lifecycle.finalizer import CallFinalizer
from services.call_lifecycle.metrics import CALL_LIFECYCLE_TRANSFERS, LATE_REPORT_DURATION_DRIFT_SECONDS
from services.call_lifecycle.outcome import (
    OUTCOME_FAILED,
    decide_call_outcome,
    parse_timestamp,
    should_finalize,
)

from services.call_lifecycle.report_timeout import (
    build_report_enriched_payload,
    duration_drift_seconds,
    duration_from_ended_facts,
    is_late_report,
    may_finalize_from_ended_facts,
)

logger = get_logger(__name__)

TRANSFER_STATUS_FORWARDED = "forwarded"


class CallLifecycleConsumer(BaseEventConsumer):
    """Apply call events, finalize finished calls, and retain late report material."""

    consumer_name = "call-lifecycle"
    interested_event_types = {
        EventType.CALL_RECEIVED,
        EventType.CALL_STARTED,
        EventType.CALL_ENDED,
        EventType.CALL_REPORT_RECEIVED,
        EventType.CALL_REPORT_MISSING,
        EventType.CALL_FAILED,
        EventType.CALL_TRANSFER_REQUESTED,
        EventType.CALL_TRANSFERRED,
    }

    def __init__(self, database: Database, event_bus: EventBus, settings: Settings):
        super().__init__(database, event_bus, settings)
        self.finalizer = CallFinalizer(settings)
        # One small handler method per event type (a "dispatch table").
        self.handlers = {
            EventType.CALL_RECEIVED: self.handle_call_received,
            EventType.CALL_STARTED: self.handle_call_started,
            EventType.CALL_ENDED: self.handle_call_ended,
            EventType.CALL_REPORT_RECEIVED: self.handle_call_report_received,
            EventType.CALL_REPORT_MISSING: self.handle_call_report_missing,
            EventType.CALL_FAILED: self.handle_call_failed,
            EventType.CALL_TRANSFER_REQUESTED: self.handle_transfer_requested,
            EventType.CALL_TRANSFERRED: self.handle_call_transferred,
        }

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        if event.call_id is None or event.tenant_id is None:
            logger.warning(
                "call event without call_id or tenant_id, ignoring",
                extra={"event_id": event.event_id, "event_type": event.event_type},
            )
            return
        handler = self.handlers[event.event_type]
        await handler(event, connection)

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------
    async def handle_call_received(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """The API already created the row; we only check it and log."""
        call = await repository.get_call(connection, event.tenant_id, event.call_id)
        if call is None:
            logger.warning(
                "call.received for unknown call",
                extra={"tenant_id": event.tenant_id, "call_id": event.call_id},
            )
            return
        logger.info("inbound call received", extra={"tenant_id": event.tenant_id, "call_id": event.call_id})

    async def handle_call_started(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """The customer picked up: the call is live (status in_progress)."""
        if not await self._can_move_call(event, connection, STATUS_IN_PROGRESS):
            return
        started_at = parse_timestamp(event.payload.get("started_at"))
        await repository.mark_call_in_progress(connection, event.tenant_id, event.call_id, started_at)
        logger.info("call started", extra={"tenant_id": event.tenant_id, "call_id": event.call_id})

    async def handle_call_ended(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """
        The customer hung up. Only the status changes; the call is finalized later,
        when its end-of-call report arrives (call.report.received).
        """
        if not await self._can_move_call(event, connection, STATUS_ENDED):
            return
        await repository.mark_call_ended(
            connection,
            event.tenant_id,
            event.call_id,
            ended_at=parse_timestamp(event.payload.get("ended_at")),
            ended_reason=event.payload.get("ended_reason"),
        )
        logger.info(
            "call ended, waiting for the report",
            extra={"tenant_id": event.tenant_id, "call_id": event.call_id},
        )

    async def handle_call_report_received(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """The report is the information we need to finalize: save it, then finalize the call."""
        payload = event.payload
        tenant_id = event.tenant_id

        call = await repository.lock_call(connection, tenant_id, event.call_id)
        if call is None:
            # Raising makes the base class retry, then dead-letter (so nothing is lost silently).
            raise ValueError(f"call.report.received for unknown call {event.call_id}")
        if is_late_report(call["status"]):
            await self._enrich_from_late_report(event, connection, call)
            return
        if not should_finalize(call["status"], event.event_type):
            logger.info("call already finalized, ignoring its report", extra={"call_id": event.call_id})
            return

        duration_seconds = _to_int_or_none(payload.get("duration_seconds"))
        # The report's reason wins; the hang-up's reason (call.ended) is the fallback.
        ended_reason = payload.get("ended_reason") or call["ended_reason"]

        await repository.save_call_report(
            connection,
            tenant_id,
            event.call_id,
            started_at=parse_timestamp(payload.get("started_at")),
            ended_at=parse_timestamp(payload.get("ended_at")),
            duration_seconds=duration_seconds,
            ended_reason=ended_reason,
            summary=payload.get("summary"),
            transcript=payload.get("transcript"),
            recording_url=payload.get("recording_url"),
        )
        await self._save_conversation(connection, tenant_id, event.call_id, payload.get("messages") or [])

        # Re-read so the finalizer sees the report we just saved.
        updated_call = await repository.lock_call(connection, tenant_id, event.call_id)
        if duration_seconds is None:
            # The column stays NULL; call.finalized says 0, so usage metering bills no talk time.
            logger.warning(
                "report has no known duration, talk time is not billed",
                extra={"tenant_id": tenant_id, "call_id": event.call_id},
            )
        had_conversation = bool(
            updated_call["started_at"] or payload.get("transcript") or payload.get("messages")
        )
        outcome = decide_call_outcome(ended_reason, duration_seconds, had_conversation)
        await self.finalizer.finalize(event, connection, updated_call, outcome, ended_reason)

    async def handle_call_report_missing(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """Finalize an unreported hang-up from the locked row, letting any saved report win."""
        call = await repository.lock_call(connection, event.tenant_id, event.call_id)
        if call is None:
            logger.warning(
                "call.report.missing for unknown call",
                extra={"tenant_id": event.tenant_id, "call_id": event.call_id},
            )
            return
        has_report = await repository.has_call_report(connection, event.tenant_id, event.call_id)
        if not may_finalize_from_ended_facts(call["status"], has_report):
            return
        await repository.set_duration_if_missing(
            connection,
            event.tenant_id,
            event.call_id,
            duration_from_ended_facts(call["started_at"], call["ended_at"]),
        )
        updated_call = await repository.lock_call(connection, event.tenant_id, event.call_id)
        outcome = decide_call_outcome(updated_call["ended_reason"], updated_call["duration_seconds"])
        await self.finalizer.finalize(event, connection, updated_call, outcome, updated_call["ended_reason"])

    async def _enrich_from_late_report(
        self, event: DomainEvent, connection: asyncpg.Connection, call: asyncpg.Record
    ) -> None:
        """Store late material and announce it without changing the first billable outcome."""
        payload = event.payload
        await repository.enrich_call_from_late_report(
            connection,
            event.tenant_id,
            event.call_id,
            started_at=parse_timestamp(payload.get("started_at")),
            ended_at=parse_timestamp(payload.get("ended_at")),
            ended_reason=payload.get("ended_reason"),
            summary=payload.get("summary"),
            transcript=payload.get("transcript"),
            recording_url=payload.get("recording_url"),
        )
        await self._save_conversation(
            connection, event.tenant_id, event.call_id, payload.get("messages") or []
        )
        enriched = event.create_follow_up(
            EventType.CALL_REPORT_ENRICHED,
            build_report_enriched_payload(payload["call_report_id"], call["status"], payload),
            self.settings.service_name,
        )
        await save_event_to_outbox(connection, enriched)
        drift = duration_drift_seconds(
            call["duration_seconds"], _to_int_or_none(payload.get("duration_seconds"))
        )
        if drift is not None:
            LATE_REPORT_DURATION_DRIFT_SECONDS.observe(drift)

    async def handle_call_failed(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """
        The call never connected, or its webhooks stopped coming. The dispatcher decides
        about retrying the job, so the job is not marked completed here.
        """
        call = await repository.lock_call(connection, event.tenant_id, event.call_id)
        if call is None:
            logger.warning(
                "call.failed for unknown call", extra={"tenant_id": event.tenant_id, "call_id": event.call_id}
            )
            return

        reason = event.payload.get("reason") or "error"
        await self.finalizer.finalize(
            event, connection, call, OUTCOME_FAILED, reason, mark_job_completed=False
        )

    async def handle_transfer_requested(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """The AI agent asked for a human. The API already saved the transfer; we only count it."""
        CALL_LIFECYCLE_TRANSFERS.labels("requested").inc()
        logger.info(
            "human handoff requested",
            extra={
                "tenant_id": event.tenant_id,
                "call_id": event.call_id,
                "transfer_id": event.payload.get("transfer_id"),
            },
        )

    async def handle_call_transferred(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """
        Vapi reported the transfer result. 'forwarded' -> the call is now with a human
        (status 'forwarding' until the report finalizes it with outcome "transferred").
        """
        transfer_status = event.payload.get("status")
        if transfer_status == TRANSFER_STATUS_FORWARDED:
            if await self._can_move_call(event, connection, STATUS_FORWARDING):
                await repository.mark_call_forwarding(connection, event.tenant_id, event.call_id)
            CALL_LIFECYCLE_TRANSFERS.labels("forwarded").inc()
        else:
            CALL_LIFECYCLE_TRANSFERS.labels("failed").inc()

        logger.info(
            "call transfer reported",
            extra={
                "tenant_id": event.tenant_id,
                "call_id": event.call_id,
                "transfer_id": event.payload.get("transfer_id"),
                "transfer_status": transfer_status,
            },
        )

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------
    async def _can_move_call(
        self, event: DomainEvent, connection: asyncpg.Connection, new_status: str
    ) -> bool:
        """
        Lock the call row and check that `new_status` is a step FORWARD.

        WHY: events may arrive twice or late (a retried event, a late webhook).
        A duplicate or late event must change nothing, so we only answer True
        when the status really moves forward (see call_status.py).
        """
        call = await repository.lock_call(connection, event.tenant_id, event.call_id)
        if call is None:
            logger.warning(
                "status event for unknown call",
                extra={
                    "tenant_id": event.tenant_id,
                    "call_id": event.call_id,
                    "event_type": event.event_type,
                },
            )
            return False
        if not can_move_to(call["status"], new_status):
            logger.info(
                "late or duplicate status event ignored",
                extra={
                    "tenant_id": event.tenant_id,
                    "call_id": event.call_id,
                    "event_type": event.event_type,
                    "current_status": call["status"],
                    "new_status": new_status,
                },
            )
            return False
        return True

    async def _save_conversation(
        self, connection: asyncpg.Connection, tenant_id: str, call_id: str, messages: list[dict]
    ) -> None:
        """Store every line of the conversation; its index in the list is its position."""
        for position, message in enumerate(messages):
            await repository.save_call_message(
                connection,
                tenant_id,
                call_id,
                position,
                role=message.get("role") or "unknown",
                content=message.get("content") or "",
                spoken_at=parse_timestamp(message.get("spoken_at")),
            )


def _to_int_or_none(value) -> int | None:
    """Durations may arrive as 12.7 or "12"; the database column is an INT. Unreadable = unknown."""
    if value is None or value == "":
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError, OverflowError):
        return None
