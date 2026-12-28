"""Enrich archived material and dashboard summaries without repeating call follow-ups."""

from typing import Any

import asyncpg

from shared.config import Settings
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry.logging_setup import get_logger
from services.post_call_processor import repository
from services.post_call_processor.analysis.base import OUTCOME_COMPLETED, OUTCOME_FAILED
from services.post_call_processor.call_context import build_conversation_lines
from services.post_call_processor.call_memory import correct_call_memory, had_real_conversation
from services.post_call_processor.follow_ups import build_artifacts_requested_payload
from services.post_call_processor.handoff import parse_uuid_or_none
from services.post_call_processor.metrics import POST_CALL_LATE_REPORTS

logger = get_logger(__name__)
LATE_REPORT_RESULTS = ("artifacts_requested", "summary_registered", "both", "nothing_to_do")
INVALID_REPORT_ID_MESSAGE = "call.report.enriched without a valid call_report_id"
UNKNOWN_REPORT_MESSAGE = "call.report.enriched for unknown call or report"


def summary_to_register(
    post_processed: bool, call_summary: str | None, report_summary: str | None
) -> str | None:
    """Use provider text only after analysis, avoiding blank or equivalent updates."""
    summary = (report_summary or "").strip()
    if post_processed and summary and summary != (call_summary or "").strip():
        return summary
    return None


def late_report_result(artifacts_requested: bool, summary_registered: bool) -> str:
    """Describe the two independent enrichment outcomes with a bounded label."""
    if artifacts_requested and summary_registered:
        return "both"
    if artifacts_requested:
        return "artifacts_requested"
    return "summary_registered" if summary_registered else "nothing_to_do"


class LateReportStep:
    """Apply tenant-scoped enrichment within the consumer's existing transaction."""

    def __init__(self, settings: Settings):
        self.settings = settings

    async def handle_prepared(
        self, event: DomainEvent, connection: asyncpg.Connection, prepared: Any
    ) -> None:
        call_report_id = parse_uuid_or_none(event.payload.get("call_report_id"))
        if call_report_id is None:
            raise ValueError(INVALID_REPORT_ID_MESSAGE)
        row = await repository.lock_late_report(connection, event.tenant_id, event.call_id, call_report_id)
        if row is None:
            raise ValueError(UNKNOWN_REPORT_MESSAGE)

        has_transcript = bool(row["transcript"]) or await repository.call_has_messages(
            connection, event.tenant_id, event.call_id
        )
        missing_transcript = has_transcript and not await repository.call_artifact_exists(
            connection, event.tenant_id, event.call_id, "transcript"
        )
        missing_recording = bool(row["recording_url"]) and not await repository.call_artifact_exists(
            connection, event.tenant_id, event.call_id, "recording"
        )
        artifacts_requested = missing_transcript or missing_recording
        if artifacts_requested:
            await save_event_to_outbox(
                connection,
                event.create_follow_up(
                    EventType.POST_CALL_ARTIFACTS_REQUESTED,
                    build_artifacts_requested_payload(row["recording_url"], has_transcript),
                    self.settings.service_name,
                ),
            )

        summary = summary_to_register(
            row["post_processed_at"] is not None, row["call_summary"], row["report_summary"]
        )
        summary_registered = summary is not None and await repository.replace_call_summary(
            connection, event.tenant_id, event.call_id, summary
        )
        if summary_registered:
            await self._correct_memory(event, connection, row, summary)
        result = late_report_result(artifacts_requested, summary_registered)
        POST_CALL_LATE_REPORTS.labels(result).inc()
        logger.info(
            "late call report enriched",
            extra={
                "tenant_id": event.tenant_id,
                "call_id": event.call_id,
                "call_report_id": str(call_report_id),
                "summary_present": event.payload.get("summary_present"),
                "recording_present": event.payload.get("recording_present"),
                "result": result,
            },
        )

    async def _correct_memory(
        self, event: DomainEvent, connection: asyncpg.Connection, row: asyncpg.Record, summary: str
    ) -> None:
        """The customer's memory must tell the same story as the call it came from."""
        if row["customer_id"] is None:
            return
        messages = await repository.list_call_messages(connection, event.tenant_id, event.call_id)
        lines = build_conversation_lines(messages, row["transcript"])
        outcome = OUTCOME_FAILED if row["status"] == "failed" else OUTCOME_COMPLETED
        if had_real_conversation(outcome, row["ended_reason"], lines):
            await correct_call_memory(
                connection, event.tenant_id, event.call_id, row["customer_id"], row["ended_at"], summary
            )
