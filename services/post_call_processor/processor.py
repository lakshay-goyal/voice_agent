"""
PostCallProcessor - runs the post-call workflow for ONE finalized call.

Everything below happens inside the consumer's one transaction, so the call row
update and every follow-up event (artifact.stored, call_job.scheduled,
notification.requested, call.post_processed) are committed together or not at all.

After-call steps (ids from docs/ARCHITECTURE_REVIEW.md section 8e):

    A7   store transcript + recording          (CallArtifactArchiver)
    A8   register / generate the summary       (CallAnalyzer)
    A9   intent + resolution status            (CallAnalyzer)
    A14  book a callback if one is needed      (callbacks.py, before saving: it changes the status)
    A9   save intent / resolution / summary on the call
    A10  record the outcome in the CRM         (CrmUpdater)
    A11  ask for notifications                 (notifications.py)
         emit call.post_processed

External side effects and retries:
    The storage upload, the recording download and the CRM update happen BEFORE
    the transaction commits. If anything later fails, the whole event is retried
    by the base class and those steps run again - which is safe because each one
    is idempotent (same object key, UNIQUE artifact row, CRM entry keyed by call id).

    A CRM outage RAISES (CrmUnavailableError): the event is retried with back-off
    and, after the last retry, dead-lettered (replayable). We chose that over
    "skip and carry on" because a silently missing CRM entry is never fixed later,
    while a delayed one is. A CRM that REJECTS our request (4xx, e.g. a summary that
    is too long) is not an outage: retrying cannot fix it, so it only counts as
    "not updated". Storage / recording problems, in contrast, are only
    logged: the transcript and recording URL are also kept in the database.
"""

from uuid import UUID

import asyncpg

from shared.commerce.store_lookup import find_store_id_for_tenant
from shared.config import Settings
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.post_call_processor import repository
from services.post_call_processor.analysis.base import (
    RESOLUTION_CALLBACK_SCHEDULED,
    CallAnalysis,
    CallAnalyzer,
)
from services.post_call_processor.artifacts.archiver import CallArtifactArchiver
from services.post_call_processor.call_context import (
    FinishedCall,
    build_call_facts,
    build_conversation_lines,
    build_finished_call,
    callback_booked_during_call,
    messages_for_archive,
)
from services.post_call_processor.callbacks import (
    decide_callback,
    no_answer_redial_expected,
    schedule_callback,
)
from services.post_call_processor.crm.base import CallOutcomeRecord, CrmUpdater
from services.post_call_processor.metrics import (
    POST_CALL_CALLBACKS,
    POST_CALL_CRM_UPDATES,
    POST_CALL_NOTIFICATIONS,
    POST_CALL_PROCESSED,
)
from services.post_call_processor.notifications import plan_notifications, request_notifications

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class PostCallProcessor:
    """Analyze a finalized call, store artifacts, and arrange the required follow-ups."""

    def __init__(
        self,
        settings: Settings,
        archiver: CallArtifactArchiver,
        analyzer: CallAnalyzer,
        crm_updater: CrmUpdater,
    ):
        self.settings = settings
        self.archiver = archiver
        self.analyzer = analyzer
        self.crm_updater = crm_updater
        self.source_service = settings.service_name

    async def process(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        tenant_id = event.tenant_id
        call_row = await repository.lock_finished_call(connection, tenant_id, event.call_id)
        if call_row is None:
            # Raising makes the base class retry, then dead-letter (nothing is lost silently).
            raise ValueError(f"call.finalized for unknown call {event.call_id}")
        if call_row["post_processed_at"] is not None:
            logger.info(
                "call already post-processed, skipping",
                extra={"tenant_id": tenant_id, "call_id": event.call_id},
            )
            return

        message_rows = await repository.list_call_messages(connection, tenant_id, event.call_id)
        tool_rows = await repository.list_tool_uses(connection, tenant_id, event.call_id)
        finished_call = build_finished_call(call_row, event.payload)

        with tracer.start_as_current_span("post_call.process") as span:
            span.set_attribute("call.id", finished_call.call_id)
            span.set_attribute("call.outcome", finished_call.outcome)

            await self.store_artifacts(event, connection, finished_call, message_rows)

            lines = build_conversation_lines(message_rows, finished_call.transcript)
            analysis = await self.analyzer.analyze(build_call_facts(finished_call, lines, tool_rows))

            callback_job_id = await self.book_callback_if_needed(
                event, connection, finished_call, analysis, callback_booked_during_call(tool_rows)
            )
            resolution_status = (
                RESOLUTION_CALLBACK_SCHEDULED if callback_job_id else analysis.resolution_status
            )
            await repository.save_post_call_conclusions(
                connection,
                tenant_id,
                finished_call.call_id,
                analysis.intent,
                resolution_status,
                analysis.summary,
            )

            crm_updated = await self.update_crm(
                event, connection, finished_call, analysis.intent, resolution_status, analysis.summary
            )
            notification_requested = await self.request_follow_up_notifications(
                event, connection, finished_call, resolution_status, analysis.summary
            )

            await self.emit_post_processed(
                event,
                connection,
                analysis,
                resolution_status,
                crm_updated,
                notification_requested,
                callback_job_id,
            )
            span.set_attribute("call.intent", analysis.intent)
            span.set_attribute("call.resolution_status", resolution_status)

        POST_CALL_PROCESSED.labels(resolution_status).inc()
        logger.info(
            "call post-processed",
            extra={
                "tenant_id": tenant_id,
                "call_id": finished_call.call_id,
                "intent": analysis.intent,
                "resolution_status": resolution_status,
                "crm_updated": crm_updated,
                "notification_requested": notification_requested,
                "callback_call_job_id": callback_job_id,
            },
        )

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------
    async def store_artifacts(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        finished_call: FinishedCall,
        message_rows: list,
    ) -> None:
        """After-call step A7. A call without any conversation (e.g. no answer) gets no transcript file."""
        if message_rows or finished_call.transcript:
            await self.archiver.archive_transcript(
                event,
                connection,
                transcript=finished_call.transcript,
                summary=finished_call.provider_summary,
                ended_reason=finished_call.ended_reason,
                messages=messages_for_archive(message_rows),
            )
        await self.archiver.archive_recording(event, connection, finished_call.recording_url)

    async def book_callback_if_needed(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        finished_call: FinishedCall,
        analysis: CallAnalysis,
        callback_already_booked: bool,
    ) -> str | None:
        """After-call step A14. Returns the new call job id, or None when no callback was booked."""
        decision = decide_callback(finished_call, analysis.needs_callback, callback_already_booked)
        POST_CALL_CALLBACKS.labels(decision.reason).inc()
        if not decision.should_schedule:
            return None
        return await schedule_callback(
            event,
            connection,
            finished_call,
            analysis.intent,
            self.settings.post_call_callback_delay_seconds,
            self.source_service,
        )

    async def update_crm(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        finished_call: FinishedCall,
        intent: str,
        resolution_status: str,
        summary: str,
    ) -> bool:
        """After-call step A10. Only calls with a known customer; the store id comes from OUR tenant_integrations."""
        if finished_call.customer_id is None or not finished_call.customer_phone:
            POST_CALL_CRM_UPDATES.labels("skipped_no_customer").inc()
            return False

        store_id = await find_store_id_for_tenant(connection, UUID(str(event.tenant_id)))
        if store_id is None:
            POST_CALL_CRM_UPDATES.labels("skipped_no_store").inc()
            return False

        record = CallOutcomeRecord(
            call_id=finished_call.call_id,
            customer_phone=finished_call.customer_phone,
            intent=intent,
            resolution_status=resolution_status,
            summary=summary,
        )
        # CrmUnavailableError is NOT caught on purpose: the event is retried (see module docstring).
        updated = await self.crm_updater.record_call_outcome(str(event.tenant_id), store_id, record)
        POST_CALL_CRM_UPDATES.labels("updated" if updated else "not_updated").inc()
        return updated

    async def request_follow_up_notifications(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        finished_call: FinishedCall,
        resolution_status: str,
        summary: str,
    ) -> bool:
        """After-call step A11. Returns True when at least one notification.requested was saved."""
        support_email = await repository.get_tenant_alert_email(connection, event.tenant_id)
        planned = plan_notifications(
            finished_call,
            resolution_status,
            summary,
            support_email or self.settings.support_team_email,
            redial_expected=no_answer_redial_expected(finished_call, self.settings.max_no_answer_redials),
        )
        await request_notifications(event, connection, planned, self.source_service)
        for notification in planned:
            POST_CALL_NOTIFICATIONS.labels(notification.template).inc()
        return len(planned) > 0

    async def emit_post_processed(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        analysis: CallAnalysis,
        resolution_status: str,
        crm_updated: bool,
        notification_requested: bool,
        callback_call_job_id: str | None,
    ) -> None:
        """The last step: tell everybody what we concluded (payload in docs/CONTRACTS.md)."""
        post_processed_event = event.create_follow_up(
            EventType.CALL_POST_PROCESSED,
            {
                "intent": analysis.intent,
                "resolution_status": resolution_status,
                "summary": analysis.summary,
                "crm_updated": crm_updated,
                "notification_requested": notification_requested,
                "callback_call_job_id": callback_call_job_id,
            },
            self.source_service,
        )
        await save_event_to_outbox(connection, post_processed_event)
