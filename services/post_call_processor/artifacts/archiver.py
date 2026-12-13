"""Upload call artifacts during prepare; record references in a later short transaction.

Deterministic object keys and unique artifact rows make retries idempotent.
Storage/download failures are logged and counted so each artifact can proceed
independently; missing copies remain recoverable from database facts/provider URLs.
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
    """Keep external uploads separate from transactional artifact registration."""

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

    async def upload_transcript(
        self,
        tenant_id: str,
        call_id: str,
        transcript: str | None,
        summary: str | None,
        ended_reason: str | None,
        messages: list[dict],
    ) -> StoredObject | None:
        """Upload the transcript document without touching the database."""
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

        return stored_object

    async def upload_recording(
        self, tenant_id: str, call_id: str, recording_url: str | None
    ) -> StoredObject | None:
        """Download and upload the provider recording without a database transaction."""
        if not recording_url or self.recording_downloader is None:
            return None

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

        return stored_object

    async def record_artifact(
        self, event: DomainEvent, connection: asyncpg.Connection, kind: str, stored_object: StoredObject
    ) -> bool:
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
            return False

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

        return True
