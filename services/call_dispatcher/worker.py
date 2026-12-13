"""
CallDispatcherWorker - the object run_worker() starts.

There is no polling loop: all work arrives over HTTP (task queue + scheduler),
so run_forever() only waits until shutdown. The HTTP server itself is run by
shared/worker_runner.py, which serves our `http_router`.
"""

import asyncio

from shared.config import Settings
from shared.database.connection import Database
from shared.events.event_bus import EventBus
from shared.telemetry import get_logger
from services.call_dispatcher.dispatcher import CallDispatcher
from services.call_dispatcher.job_events import DialFailureRecorder, DispatchEvents
from services.call_dispatcher.reconciliation import DispatchReconciler
from services.call_dispatcher.repository import DispatchRepository
from services.call_dispatcher.routes import build_dispatcher_router
from services.call_dispatcher.voice_providers.factory import create_voice_provider

logger = get_logger(__name__)


class CallDispatcherWorker:
    """Run call dispatching alongside the internal routes used to trigger jobs."""

    def __init__(self, dispatcher: CallDispatcher, reconciler: DispatchReconciler):
        self.dispatcher = dispatcher
        self.reconciler = reconciler
        self.http_router = build_dispatcher_router(dispatcher, reconciler)
        self.stop_requested = asyncio.Event()

    async def run_forever(self) -> None:
        logger.info(
            "call dispatcher ready for HTTP tasks", extra={"provider": self.dispatcher.voice_provider.name}
        )
        await self.stop_requested.wait()
        logger.info("call dispatcher stopped")

    def stop(self) -> None:
        self.stop_requested.set()


def create_call_dispatcher(
    database: Database, event_bus: EventBus, settings: Settings
) -> CallDispatcherWorker:
    """
    FACTORY: builds the dispatcher with all its parts.

    The event bus is not used here on purpose: the dispatcher only writes
    events to the outbox, and the outbox relay publishes them.
    """
    repository = DispatchRepository(database)
    voice_provider = create_voice_provider(settings)
    events = DispatchEvents(settings)
    failure_recorder = DialFailureRecorder(settings, repository, events)
    dispatcher = CallDispatcher(settings, database, repository, voice_provider, events, failure_recorder)
    reconciler = DispatchReconciler(settings, database, repository, voice_provider, events, failure_recorder)
    return CallDispatcherWorker(dispatcher, reconciler)
