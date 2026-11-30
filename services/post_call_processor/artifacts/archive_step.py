"""Prepare artifact uploads without locks, then persist new references atomically."""

from dataclasses import dataclass
from shared.events import DomainEvent
from shared.storage import StoredObject
from services.post_call_processor import repository
from services.post_call_processor.artifacts.archiver import CallArtifactArchiver, RECORDING_ARTIFACT_KIND
from services.post_call_processor.artifacts.transcript_document import TRANSCRIPT_ARTIFACT_KIND
from services.post_call_processor.call_context import build_finished_call, messages_for_archive


@dataclass(frozen=True)
class PreparedArtifacts:
    """Uploaded objects awaiting transactional registration, transcript first."""

    stored: tuple[tuple[str, StoredObject], ...]


class ArtifactArchiveStep:
    """Skip existing artifacts before external I/O and register only successful uploads."""

    def __init__(self, database, archiver: CallArtifactArchiver):
        self.database = database
        self.archiver = archiver

    async def prepare(self, event: DomainEvent) -> PreparedArtifacts:
        row = await repository.read_finished_call(self.database, event.tenant_id, event.call_id)
        if row is None:
            raise ValueError(f"artifacts requested for unknown call {event.call_id}")
        call = build_finished_call(row, event.payload)
        messages = await repository.list_call_messages(self.database, event.tenant_id, event.call_id)
        stored = []
        if (messages or call.transcript) and not await repository.call_artifact_exists(
            self.database, event.tenant_id, event.call_id, TRANSCRIPT_ARTIFACT_KIND
        ):
            transcript = await self.archiver.upload_transcript(
                event.tenant_id,
                event.call_id,
                call.transcript,
                call.provider_summary,
                call.ended_reason,
                messages_for_archive(messages),
            )
            if transcript is not None:
                stored.append((TRANSCRIPT_ARTIFACT_KIND, transcript))
        if call.recording_url and not await repository.call_artifact_exists(
            self.database, event.tenant_id, event.call_id, RECORDING_ARTIFACT_KIND
        ):
            recording = await self.archiver.upload_recording(
                event.tenant_id, event.call_id, call.recording_url
            )
            if recording is not None:
                stored.append((RECORDING_ARTIFACT_KIND, recording))
        return PreparedArtifacts(tuple(stored))

    async def handle_prepared(self, event: DomainEvent, connection, prepared: PreparedArtifacts) -> None:
        if not isinstance(prepared, PreparedArtifacts):
            raise TypeError("expected PreparedArtifacts")
        for kind, stored in prepared.stored:
            await self.archiver.record_artifact(event, connection, kind, stored)
