"""
PostCallProcessorConsumer - consumer group "post-call-processor".

    call.finalized           -> the post-call workflow (processor.py)
    call.transfer_requested  -> live heads-up e-mail to support (handoff.py explains why here)

The consumer only wires things together; the workflow itself lives in
processor.py. Every swappable part comes from a factory (and tests can pass
their own): storage, call analyzer, CRM updater.

The base class gives us idempotency (processed_events in the same transaction),
non-blocking retries, dead-lettering, tracing and metrics.
"""

import asyncpg

from shared.config import Settings
from shared.database.connection import Database
from shared.events import BaseEventConsumer, DomainEvent, EventBus, EventType
from shared.storage import StorageProvider, create_storage_provider
from shared.telemetry.logging_setup import get_logger

from services.post_call_processor.analysis import CallAnalyzer, create_call_analyzer
from services.post_call_processor.artifacts.archiver import CallArtifactArchiver
from services.post_call_processor.artifacts.recording_downloader import RecordingDownloader
from services.post_call_processor.crm import CrmUpdater, create_crm_updater
from services.post_call_processor.handoff import send_handoff_heads_up
from services.post_call_processor.processor import PostCallProcessor

logger = get_logger(__name__)


class PostCallProcessorConsumer(BaseEventConsumer):
    """Start post-call processing when a finalized call event arrives."""

    consumer_name = "post-call-processor"
    interested_event_types = {EventType.CALL_FINALIZED, EventType.CALL_TRANSFER_REQUESTED}

    def __init__(
        self,
        database: Database,
        event_bus: EventBus,
        settings: Settings,
        storage: StorageProvider | None = None,
        analyzer: CallAnalyzer | None = None,
        crm_updater: CrmUpdater | None = None,
    ):
        super().__init__(database, event_bus, settings)
        archiver = CallArtifactArchiver(
            storage or create_storage_provider(settings),
            settings.service_name,
            RecordingDownloader(settings),
        )
        self.processor = PostCallProcessor(
            settings,
            archiver,
            analyzer or create_call_analyzer(settings),
            crm_updater or create_crm_updater(settings),
        )

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        if event.call_id is None or event.tenant_id is None:
            logger.warning(
                "call event without call_id or tenant_id, ignoring",
                extra={"event_id": event.event_id, "event_type": event.event_type},
            )
            return
        if event.event_type == EventType.CALL_TRANSFER_REQUESTED:
            await send_handoff_heads_up(event, connection, self.settings)
            return
        await self.processor.process(event, connection)
