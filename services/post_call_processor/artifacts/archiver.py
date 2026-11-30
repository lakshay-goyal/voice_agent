"""
CallArtifactArchiver - puts the transcript (and recording) of a finished call into Cloud Storage.

After-call step A7 ("store the transcript and recording references"), run by the
post-call processor after call.finalized. Diagram: --"Artifact references"--> Cloud Storage.
Application code uploads the bytes; the database keeps only a reference
row in `call_artifacts` (key, size, content type).

Idempotency:
    The object key is deterministic: tenants/<tenant>/calls/<call_id>/transcript.json
    A retry (or a replayed event) overwrites the same object with the same
    bytes, and UNIQUE (call_id, kind) stops a second row. `artifact.stored`
    is only emitted when the row was really inserted.

Recordings:
    Vapi gives us a `recording_url` that points at THEIR storage (it can expire).
    `archive_recording` downloads it (only from allowed hosts, size-capped, see
    recording_downloader.py) and stores our own copy at
    tenants/<tenant>/calls/<call_id>/recording.wav, kind 'recording'.
    `calls.recording_url` keeps the provider URL either way.

Storage / download outage:
    The transcript also lives in the database (calls.transcript + call_messages)
    and the recording URL stays in calls.recording_url, so a storage or download
    failure must not block the rest of post-call processing. We log it, count it in a
    metric and carry on; the artifact is simply missing.

Note: both steps run inside the call.finalized transaction (like the transcript
upload), so the recording download uses short timeouts.
"""

import asyncpg

from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.storage import StorageProvider, StoredObject, build_tenant_key
from shared.telemetry.logging_setup import get_logger
from shared.telemetry.tracing import get_tracer

from services.post_call_processor import repository
from services.post_call_processor.artifacts.recording_downloader import (
    RecordingDownloader,
    RecordingDownloadError,
)
from services.post_call_processor.artifacts.transcript_document import (
    TRANSCRIPT_ARTIFACT_KIND,
    TRANSCRIPT_CONTENT_TYPE,
    TRANSCRIPT_FILE_NAME,
    build_transcript_document,
    encode_transcript_document,
)
from services.post_call_processor.metrics import POST_CALL_ARTIFACTS, POST_CALL_RECORDING_DOWNLOADS

logger = get_logger(__name__)
tracer = get_tracer(__name__)


RECORDING_ARTIFACT_KIND = "recording"
RECORDING_FILE_NAME = "recording.wav"


def transcript_storage_key(tenant_id: str, call_id: str) -> str:
    """tenants/<tenant_id>/calls/<call_id>/transcript.json"""
    return build_tenant_key(tenant_id, "calls", call_id, TRANSCRIPT_FILE_NAME)


def recording_storage_key(tenant_id: str, call_id: str) -> str:
    """tenants/<tenant_id>/calls/<call_id>/recording.wav"""
    return build_tenant_key(tenant_id, "calls", call_id, RECORDING_FILE_NAME)


class CallArtifactArchiver:
    """Stores call artifacts and records their references (one transaction with the event)."""

    def __init__(
        self,
        storage: StorageProvider,
        source_service: str,
        recording_downloader: RecordingDownloader | None = None,
    ):
        self.storage = storage
        self.source_service = source_service
        # None = recordings are not copied (e.g. unit tests); the provider URL is still kept.
        self.recording_downloader = recording_downloader

    async def archive_transcript(
        self,
        event: DomainEvent,
        connection: asyncpg.Connection,
        transcript: str | None,
        summary: str | None,
        ended_reason: str | None,
        messages: list[dict],
    ) -> None:
        tenant_id = event.tenant_id
        call_id = event.call_id
        storage_key = transcript_storage_key(tenant_id, call_id)

        document = build_transcript_document(call_id, tenant_id, transcript, summary, ended_reason, messages)
        data = encode_transcript_document(document)

        with tracer.start_as_current_span("post_call.store_transcript_artifact") as span:
            span.set_attribute("call.id", call_id)
            span.set_attribute("artifact.size_bytes", len(data))
            try:
                stored_object = await self.storage.put_object(storage_key, data, TRANSCRIPT_CONTENT_TYPE)
            except Exception as error:  # noqa: BLE001 - any storage problem is handled the same way
                span.record_exception(error)
                POST_CALL_ARTIFACTS.labels(TRANSCRIPT_ARTIFACT_KIND, "storage_error").inc()
                logger.error(
                    "could not store transcript artifact, continuing without it",
                    extra={"tenant_id": tenant_id, "call_id": call_id, "error": type(error).__name__},
                )
                return

        await self._record_artifact(event, connection, TRANSCRIPT_ARTIFACT_KIND, stored_object)

    async def archive_recording(
        self, event: DomainEvent, connection: asyncpg.Connection, recording_url: str | None
    ) -> None:
        """Copy the provider's recording into our storage. Never raises: a failure only loses the copy."""
        tenant_id = event.tenant_id
        call_id = event.call_id
        if not recording_url or self.recording_downloader is None:
            return  # e.g. a no-answer call has no recording

        # A replayed call.finalized must not download the file again.
        if await repository.call_artifact_exists(connection, tenant_id, call_id, RECORDING_ARTIFACT_KIND):
            POST_CALL_ARTIFACTS.labels(RECORDING_ARTIFACT_KIND, "already_stored").inc()
            return

        with tracer.start_as_current_span("post_call.store_recording_artifact") as span:
            span.set_attribute("call.id", call_id)
            try:
                recording = await self.recording_downloader.download(recording_url)
            except RecordingDownloadError as error:
                span.record_exception(error)
                POST_CALL_RECORDING_DOWNLOADS.labels(error.reason).inc()
                logger.warning(
                    "could not download call recording, keeping only the provider URL",
                    extra={"tenant_id": tenant_id, "call_id": call_id, "reason": error.reason},
                )
                return
            POST_CALL_RECORDING_DOWNLOADS.labels("downloaded").inc()
            span.set_attribute("artifact.size_bytes", len(recording.data))

            storage_key = recording_storage_key(tenant_id, call_id)
            try:
                stored_object = await self.storage.put_object(
                    storage_key, recording.data, recording.content_type
                )
            except Exception as error:  # noqa: BLE001 - any storage problem is handled the same way
                span.record_exception(error)
                POST_CALL_ARTIFACTS.labels(RECORDING_ARTIFACT_KIND, "storage_error").inc()
                logger.warning(
                    "could not store call recording, keeping only the provider URL",
                    extra={"tenant_id": tenant_id, "call_id": call_id, "error": type(error).__name__},
                )
                return

        await self._record_artifact(event, connection, RECORDING_ARTIFACT_KIND, stored_object)

    async def _record_artifact(
        self, event: DomainEvent, connection: asyncpg.Connection, kind: str, stored_object: StoredObject
    ) -> None:
        """Insert the call_artifacts row and, only when it is new, emit artifact.stored (same transaction)."""
        tenant_id = event.tenant_id
        call_id = event.call_id
        artifact_id = await repository.insert_call_artifact(
            connection,
            tenant_id,
            call_id,
            kind,
            stored_object.key,
            stored_object.content_type,
            stored_object.size_bytes,
        )
        if artifact_id is None:
            POST_CALL_ARTIFACTS.labels(kind, "already_stored").inc()
            logger.info(
                "call artifact already recorded",
                extra={"tenant_id": tenant_id, "call_id": call_id, "kind": kind},
            )
            return

        stored_event = event.create_follow_up(
            EventType.ARTIFACT_STORED,
            {
                "artifact_id": artifact_id,
                "kind": kind,
                "storage_key": stored_object.key,
                "content_type": stored_object.content_type,
                "size_bytes": stored_object.size_bytes,
            },
            self.source_service,
        )
        await save_event_to_outbox(connection, stored_event)
        POST_CALL_ARTIFACTS.labels(kind, "stored").inc()
        logger.info(
            "call artifact stored",
            extra={
                "tenant_id": tenant_id,
                "call_id": call_id,
                "artifact_id": artifact_id,
                "kind": kind,
                "size_bytes": stored_object.size_bytes,
            },
        )
