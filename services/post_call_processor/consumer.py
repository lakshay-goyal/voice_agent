"""Wire finalized fan-out, artifacts, analysis, CRM, late reports and live transfer heads-up.

The shared consumer runs preparation before its transaction and deduplicates
before any external I/O. Each step owns its focused business decisions.
"""

from collections.abc import Awaitable, Callable
from typing import Any
import asyncpg
from shared.config import Settings
from shared.crm import CrmProvider, create_crm_provider
from shared.database.connection import Database
from shared.events import BaseEventConsumer, DomainEvent, EventBus, EventType
from shared.storage import StorageProvider, create_storage_provider
from shared.telemetry.logging_setup import get_logger
from services.post_call_processor.analysis import CallAnalyzer, create_call_analyzer
from services.post_call_processor.artifacts.archiver import CallArtifactArchiver
from services.post_call_processor.artifacts.archive_step import ArtifactArchiveStep
from services.post_call_processor.artifacts.recording_downloader import RecordingDownloader
from services.post_call_processor.crm_update import CrmUpdateStep
from services.post_call_processor.finalized import handle_call_finalized
from services.post_call_processor.handoff import send_handoff_heads_up
from services.post_call_processor.late_report import LateReportStep
from services.post_call_processor.processor import PostCallProcessor

Handler = Callable[[DomainEvent, asyncpg.Connection, Any], Awaitable[None]]
logger = get_logger(__name__)


class PostCallProcessorConsumer(BaseEventConsumer):
    """Dispatch independently retried post-call steps through the shared prepare seam."""

    consumer_name = "post-call-processor"
    interested_event_types = {
        EventType.CALL_FINALIZED,
        EventType.CALL_REPORT_ENRICHED,
        EventType.CALL_TRANSFER_REQUESTED,
        EventType.POST_CALL_ARTIFACTS_REQUESTED,
        EventType.POST_CALL_ANALYSIS_REQUESTED,
        EventType.POST_CALL_CRM_UPDATE_REQUESTED,
    }

    def __init__(
        self,
        database: Database,
        event_bus: EventBus,
        settings: Settings,
        storage: StorageProvider | None = None,
        analyzer: CallAnalyzer | None = None,
        crm_provider: CrmProvider | None = None,
        recording_downloader: RecordingDownloader | None = None,
    ):
        super().__init__(database, event_bus, settings)
        archiver = CallArtifactArchiver(
            storage or create_storage_provider(settings),
            settings.service_name,
            recording_downloader if recording_downloader is not None else RecordingDownloader(settings),
        )
        self.artifact_step = ArtifactArchiveStep(database, archiver)
        self.analysis_step = PostCallProcessor(database, settings, analyzer or create_call_analyzer(settings))
        self.crm_step = CrmUpdateStep(database, crm_provider or create_crm_provider(settings))
        self.late_report_step = LateReportStep(settings)
        self.preparers: dict[str, Callable[[DomainEvent], Awaitable[Any]]] = {
            EventType.POST_CALL_ARTIFACTS_REQUESTED: self.artifact_step.prepare,
            EventType.POST_CALL_ANALYSIS_REQUESTED: self.analysis_step.prepare,
            EventType.POST_CALL_CRM_UPDATE_REQUESTED: self.crm_step.prepare,
        }
        self.handlers: dict[str, Handler] = {
            EventType.CALL_FINALIZED: self._handle_finalized,
            EventType.CALL_REPORT_ENRICHED: self.late_report_step.handle_prepared,
            EventType.CALL_TRANSFER_REQUESTED: self._handle_transfer,
            EventType.POST_CALL_ARTIFACTS_REQUESTED: self.artifact_step.handle_prepared,
            EventType.POST_CALL_ANALYSIS_REQUESTED: self.analysis_step.handle_prepared,
            EventType.POST_CALL_CRM_UPDATE_REQUESTED: self.crm_step.handle_prepared,
        }

    async def _handle_finalized(self, event, connection, prepared) -> None:
        await handle_call_finalized(event, connection, prepared, self.settings.service_name)

    async def _handle_transfer(self, event, connection, prepared) -> None:
        await send_handoff_heads_up(event, connection, self.settings)

    def _missing_ids(self, event: DomainEvent) -> bool:
        if event.call_id is None or event.tenant_id is None:
            logger.warning(
                "call event without call_id or tenant_id, ignoring",
                extra={"event_id": event.event_id, "event_type": event.event_type},
            )
            return True
        return False

    async def prepare(self, event: DomainEvent) -> Any:
        if self._missing_ids(event):
            return None
        preparer = self.preparers.get(event.event_type)
        return await preparer(event) if preparer else None

    async def handle_prepared(
        self, event: DomainEvent, connection: asyncpg.Connection, prepared: Any
    ) -> None:
        if self._missing_ids(event):
            return
        handler = self.handlers.get(event.event_type)
        if handler:
            await handler(event, connection, prepared)

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        await self.handle_prepared(event, connection, None)
