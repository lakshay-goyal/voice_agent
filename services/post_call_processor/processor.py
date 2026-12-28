"""Prepare analysis without a transaction, then commit conclusions under the call lock.

A8/A9 analyze the saved conversation; A14 schedules callbacks; A11 plans
notifications. CRM is queued separately so its outages cannot roll back these
conclusions or delay the already requested notifications.
"""

from dataclasses import dataclass
from uuid import UUID
import asyncpg
from shared.commerce.store_lookup import find_store_id_for_tenant
from shared.config import Settings
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from services.post_call_processor import repository
from services.post_call_processor.analysis.base import (
    RESOLUTION_CALLBACK_SCHEDULED,
    CallAnalysis,
    CallAnalyzer,
)
from services.post_call_processor.call_context import (
    FinishedCall,
    build_call_facts,
    build_conversation_lines,
    build_finished_call,
    callback_booked_during_call,
)
from services.post_call_processor.call_memory import (
    PreparedMemory,
    had_real_conversation,
    prepare_call_memory,
    save_call_memory,
)
from services.post_call_processor.callbacks import (
    decide_callback,
    no_answer_redial_expected,
    schedule_callback,
)
from services.post_call_processor.follow_ups import (
    build_crm_update_requested_payload,
    build_post_processed_payload,
)
from services.post_call_processor.metrics import (
    POST_CALL_CALLBACKS,
    POST_CALL_CRM_UPDATES,
    POST_CALL_NOTIFICATIONS,
    POST_CALL_PROCESSED,
)
from services.post_call_processor.notifications import plan_notifications, request_notifications

logger = get_logger(__name__)


@dataclass(frozen=True)
class PreparedAnalysis:
    """Conclusions computed outside the lock; analysis None means already processed."""

    analysis: CallAnalysis | None
    memory: PreparedMemory | None = None  # None = nothing worth remembering


class PostCallProcessor:
    """Separate analyzer I/O from atomic conclusions and follow-up decisions."""

    def __init__(self, database: Database, settings: Settings, analyzer: CallAnalyzer):
        self.database = database
        self.settings = settings
        self.analyzer = analyzer
        self.source_service = settings.service_name

    async def prepare(self, event: DomainEvent) -> PreparedAnalysis:
        row = await repository.read_finished_call(self.database, event.tenant_id, event.call_id)
        if row is None:
            raise ValueError(f"analysis requested for unknown call {event.call_id}")
        if row["post_processed_at"] is not None:
            return PreparedAnalysis(None)
        messages = await repository.list_call_messages(self.database, event.tenant_id, event.call_id)
        tools = await repository.list_tool_uses(self.database, event.tenant_id, event.call_id)
        call = build_finished_call(row, event.payload)
        lines = build_conversation_lines(messages, call.transcript)
        analysis = await self.analyzer.analyze(build_call_facts(call, lines, tools))
        memory = None
        if call.customer_id is not None and had_real_conversation(call.outcome, call.ended_reason, lines):
            memory = await prepare_call_memory(self.settings, analysis.summary)
        return PreparedAnalysis(analysis, memory)

    async def handle_prepared(self, event: DomainEvent, connection, prepared: PreparedAnalysis) -> None:
        if not isinstance(prepared, PreparedAnalysis):
            raise TypeError("expected PreparedAnalysis")
        row = await repository.lock_finished_call(connection, event.tenant_id, event.call_id)
        if row is None:
            raise ValueError(f"analysis requested for unknown call {event.call_id}")
        if row["post_processed_at"] is not None or prepared.analysis is None:
            logger.info(
                "analysis already processed, skipping",
                extra={"tenant_id": event.tenant_id, "call_id": event.call_id},
            )
            return
        call = build_finished_call(row, event.payload)
        tools = await repository.list_tool_uses(connection, event.tenant_id, event.call_id)
        analysis = prepared.analysis
        callback_job_id = await self.book_callback_if_needed(
            event, connection, call, analysis, callback_booked_during_call(tools)
        )
        resolution = RESOLUTION_CALLBACK_SCHEDULED if callback_job_id else analysis.resolution_status
        await repository.save_post_call_conclusions(
            connection, event.tenant_id, event.call_id, analysis.intent, resolution, analysis.summary
        )
        if prepared.memory is not None and call.customer_id is not None:
            await save_call_memory(
                connection, event.tenant_id, call.call_id, call.customer_id, call.ended_at, prepared.memory
            )
        crm_requested = await self.request_crm_update(
            event, connection, call, analysis.intent, resolution, analysis.summary
        )
        notification_requested = await self.request_follow_up_notifications(
            event, connection, call, resolution, analysis.summary
        )
        await save_event_to_outbox(
            connection,
            event.create_follow_up(
                EventType.CALL_POST_PROCESSED,
                build_post_processed_payload(
                    analysis.intent,
                    resolution,
                    analysis.summary,
                    crm_requested,
                    notification_requested,
                    callback_job_id,
                ),
                self.source_service,
            ),
        )
        POST_CALL_PROCESSED.labels(resolution).inc()
        logger.info(
            "call analysis completed",
            extra={
                "tenant_id": event.tenant_id,
                "call_id": event.call_id,
                "resolution_status": resolution,
                "crm_update_requested": crm_requested,
            },
        )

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

    async def request_crm_update(
        self, event, connection, finished_call, intent, resolution_status, summary
    ) -> bool:
        """Queue CRM work only when current tenant/customer data makes it applicable."""
        if finished_call.customer_id is None or not finished_call.customer_phone:
            POST_CALL_CRM_UPDATES.labels("skipped_no_customer").inc()
            return False
        store_id = await find_store_id_for_tenant(connection, UUID(str(event.tenant_id)))
        if store_id is None:
            POST_CALL_CRM_UPDATES.labels("skipped_no_store").inc()
            return False
        await save_event_to_outbox(
            connection,
            event.create_follow_up(
                EventType.POST_CALL_CRM_UPDATE_REQUESTED,
                build_crm_update_requested_payload(
                    finished_call.customer_id, intent, resolution_status, summary
                ),
                self.source_service,
            ),
        )
        return True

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
