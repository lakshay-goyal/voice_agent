"""Fan out finalized calls using database work only in the consumer transaction."""

from shared.events import DomainEvent, EventType, save_event_to_outbox
from services.post_call_processor import repository
from services.post_call_processor.call_context import build_finished_call
from services.post_call_processor.follow_ups import (
    build_analysis_requested_payload,
    build_artifacts_requested_payload,
    needs_artifacts,
)


async def handle_call_finalized(event: DomainEvent, connection, prepared, source_service: str) -> None:
    """Lock, skip completed analysis, and queue the independent follow-up steps."""
    row = await repository.lock_finished_call(connection, event.tenant_id, event.call_id)
    if row is None:
        raise ValueError(f"call.finalized for unknown call {event.call_id}")
    if row["post_processed_at"] is not None:
        return
    call = build_finished_call(row, event.payload)
    has_transcript = bool(call.transcript) or await repository.call_has_messages(
        connection, event.tenant_id, event.call_id
    )
    if needs_artifacts(call.recording_url, has_transcript):
        await save_event_to_outbox(
            connection,
            event.create_follow_up(
                EventType.POST_CALL_ARTIFACTS_REQUESTED,
                build_artifacts_requested_payload(call.recording_url, has_transcript),
                source_service,
            ),
        )
    await save_event_to_outbox(
        connection,
        event.create_follow_up(
            EventType.POST_CALL_ANALYSIS_REQUESTED,
            build_analysis_requested_payload(call.outcome, call.ended_reason, call.provider_summary),
            source_service,
        ),
    )
