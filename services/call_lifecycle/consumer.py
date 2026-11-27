"""
CallLifecycleConsumer - keeps the `calls` table in sync with what happens on the phone
(diagram box "Call Lifecycle Manager - State / finalization").

    call.received            -> check the call row exists (just log)
    call.started             -> status in_progress
    call.transfer_requested  -> ask the tenant's support team to take over (notification)
    call.transferred         -> status forwarding (the caller is with a human now)
    call.ended               -> save the report + conversation, store the transcript
                                and a copy of the recording in Cloud Storage, then FINALIZE
    call.failed              -> status failed, then emit call.finalized + alert support
    tool.succeeded / failed  -> nothing to change (the tool count is read from
                                `tool_invocations` at finalization); only logged

Transfer details (destination, status, timestamps) are kept by the API in
`call_transfers`; this worker only moves the call's own status.

Every read and write is scoped by the event's tenant_id. The base class
already gives us idempotency, retries, dead-letter, tracing and metrics.
"""

import asyncpg

from shared.config import Settings
from shared.database.connection import Database
from shared.events import BaseEventConsumer, DomainEvent, EventBus, EventType
from shared.storage import StorageProvider, create_storage_provider
from shared.telemetry.logging_setup import get_logger

from services.call_lifecycle import notification_templates as templates
from services.call_lifecycle import repository
from services.call_lifecycle.artifacts.archiver import CallArtifactArchiver
from services.call_lifecycle.artifacts.recording_downloader import RecordingDownloader
from services.call_lifecycle.finalizer import CHANNEL_EMAIL, CallFinalizer, request_notification, resolve_support_email
from services.call_lifecycle.metrics import CALL_LIFECYCLE_TRANSFERS
from services.call_lifecycle.outcome import OUTCOME_FAILED, decide_call_outcome, parse_timestamp

logger = get_logger(__name__)

TRANSFER_STATUS_FORWARDED = "forwarded"


class CallLifecycleConsumer(BaseEventConsumer):
    consumer_name = "call-lifecycle"
    interested_event_types = {
        EventType.CALL_RECEIVED,
        EventType.CALL_STARTED,
        EventType.CALL_ENDED,
        EventType.CALL_FAILED,
        EventType.CALL_TRANSFER_REQUESTED,
        EventType.CALL_TRANSFERRED,
        EventType.TOOL_SUCCEEDED,
        EventType.TOOL_FAILED,
    }

    def __init__(
        self,
        database: Database,
        event_bus: EventBus,
        settings: Settings,
        storage: StorageProvider | None = None,
    ):
        super().__init__(database, event_bus, settings)
        self.finalizer = CallFinalizer(settings)
        # Storage can be passed in by tests; normally the factory picks it from settings.
        self.archiver = CallArtifactArchiver(
            storage or create_storage_provider(settings),
            settings.service_name,
            RecordingDownloader(settings),
        )
        # One small handler method per event type (a "dispatch table").
        self.handlers = {
            EventType.CALL_RECEIVED: self.handle_call_received,
            EventType.CALL_STARTED: self.handle_call_started,
            EventType.CALL_ENDED: self.handle_call_ended,
            EventType.CALL_FAILED: self.handle_call_failed,
            EventType.CALL_TRANSFER_REQUESTED: self.handle_transfer_requested,
            EventType.CALL_TRANSFERRED: self.handle_call_transferred,
            EventType.TOOL_SUCCEEDED: self.handle_tool_result,
            EventType.TOOL_FAILED: self.handle_tool_result,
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
            logger.warning("call.received for unknown call", extra={"tenant_id": event.tenant_id,
                                                                    "call_id": event.call_id})
            return
        logger.info("inbound call received", extra={"tenant_id": event.tenant_id, "call_id": event.call_id})

    async def handle_call_started(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        started_at = parse_timestamp(event.payload.get("started_at"))
        await repository.mark_call_in_progress(connection, event.tenant_id, event.call_id, started_at)
        logger.info("call started", extra={"tenant_id": event.tenant_id, "call_id": event.call_id})

    async def handle_call_ended(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        payload = event.payload
        tenant_id = event.tenant_id

        call = await repository.lock_call_with_customer(connection, tenant_id, event.call_id)
        if call is None:
            # Raising makes the base class retry, then dead-letter (so nothing is lost silently).
            raise ValueError(f"call.ended for unknown call {event.call_id}")
        if call["status"] in repository.FINISHED_CALL_STATUSES:
            logger.info("call already finalized, ignoring call.ended", extra={"call_id": event.call_id})
            return

        duration_seconds = _to_int_or_none(payload.get("duration_seconds"))
        ended_reason = payload.get("ended_reason")
        messages = payload.get("messages") or []

        await repository.save_end_of_call_report(
            connection,
            tenant_id,
            event.call_id,
            started_at=parse_timestamp(payload.get("started_at")),
            ended_at=parse_timestamp(payload.get("ended_at")),
            duration_seconds=duration_seconds,
            ended_reason=ended_reason,
            summary=payload.get("summary"),
            transcript=payload.get("transcript"),
            # The provider's URL is always kept; archive_recording below also stores our own copy.
            recording_url=payload.get("recording_url"),
        )
        await self._save_conversation(connection, tenant_id, event.call_id, messages)

        await self.archiver.archive_transcript(
            event,
            connection,
            transcript=payload.get("transcript"),
            summary=payload.get("summary"),
            ended_reason=ended_reason,
            messages=messages,
        )
        await self.archiver.archive_recording(event, connection, payload.get("recording_url"))

        # Re-read so the finalizer sees the report we just saved.
        updated_call = await repository.lock_call_with_customer(connection, tenant_id, event.call_id)
        outcome = decide_call_outcome(ended_reason, duration_seconds)
        await self.finalizer.finalize(event, connection, updated_call, outcome, ended_reason)

    async def handle_call_failed(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """The call never connected (dial failed). The dispatcher decides about retrying the job."""
        call = await repository.lock_call_with_customer(connection, event.tenant_id, event.call_id)
        if call is None:
            logger.warning("call.failed for unknown call", extra={"tenant_id": event.tenant_id,
                                                                  "call_id": event.call_id})
            return

        reason = event.payload.get("reason") or "error"
        await self.finalizer.finalize(event, connection, call, OUTCOME_FAILED, reason, mark_job_completed=False)

    async def handle_transfer_requested(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """The AI agent wants a human: tell the tenant's support team who is coming through."""
        tenant_id = event.tenant_id
        call = await repository.lock_call_with_customer(connection, tenant_id, event.call_id)
        customer_name = call["customer_name"] if call else None
        customer_phone = (call["customer_phone"] or call["customer_phone_number"]) if call else None

        customer_id = event.payload.get("customer_id")
        if customer_name is None and customer_id:
            customer = await repository.get_customer(connection, tenant_id, customer_id)
            if customer is not None:
                customer_name = customer["full_name"]
                customer_phone = customer_phone or customer["phone_number"]

        message = templates.human_handoff_message(event.call_id, customer_name, customer_phone,
                                                  event.payload.get("reason"))
        support_email = await resolve_support_email(connection, tenant_id, self.settings)
        await request_notification(
            event, connection, self.settings, CHANNEL_EMAIL, support_email,
            message, templates.TEMPLATE_HUMAN_HANDOFF,
        )
        CALL_LIFECYCLE_TRANSFERS.labels("requested").inc()
        logger.info("human handoff requested", extra={"tenant_id": tenant_id, "call_id": event.call_id,
                                                      "transfer_id": event.payload.get("transfer_id")})

    async def handle_call_transferred(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """
        Vapi reported the transfer result. 'forwarded' -> the call is now with a human
        (status 'forwarding' until call.ended finalizes it with outcome "transferred").
        """
        transfer_status = event.payload.get("status")
        if transfer_status == TRANSFER_STATUS_FORWARDED:
            await repository.mark_call_forwarding(connection, event.tenant_id, event.call_id)
            CALL_LIFECYCLE_TRANSFERS.labels("forwarded").inc()
        else:
            CALL_LIFECYCLE_TRANSFERS.labels("failed").inc()

        logger.info(
            "call transfer reported",
            extra={"tenant_id": event.tenant_id, "call_id": event.call_id,
                   "transfer_id": event.payload.get("transfer_id"), "transfer_status": transfer_status},
        )

    async def handle_tool_result(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        """Nothing to store: the API already wrote `tool_invocations`. Logged for the call history."""
        logger.debug(
            "tool result seen",
            extra={"tenant_id": event.tenant_id, "call_id": event.call_id, "event_type": event.event_type,
                   "tool_name": event.payload.get("tool_name")},
        )

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------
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
    """Durations may arrive as 12.7 or "12"; the database column is an INT."""
    if value is None or value == "":
        return None
    return int(round(float(value)))
