"""
WorkflowEngineConsumer - the "Event Processing / workflow handlers" box.

It listens to business events (commerce, campaigns, payments, finished calls) and turns
them into actions: call jobs (through the application scheduling interface)
or notification requests. The base class gives us idempotency (processed_events),
retries, dead-lettering and tracing; this class only looks up the right
handler in the dispatch table and records a metric.

The handler's database writes and its follow-up events are committed in the
consumer's single transaction (transactional outbox).
"""

import asyncpg

from shared.events import BaseEventConsumer, DomainEvent
from shared.telemetry import get_logger

from services.workflow_engine.dispatch_table import WORKFLOW_HANDLERS, find_handler
from services.workflow_engine.metrics import WORKFLOW_EVENTS_HANDLED
from services.workflow_engine.workflow_context import SOURCE_SERVICE_NAME, WorkflowContext

logger = get_logger(__name__)


class WorkflowEngineConsumer(BaseEventConsumer):
    """Dispatch domain events to the workflows responsible for follow-up actions."""

    consumer_name = SOURCE_SERVICE_NAME  # "workflow-engine"
    interested_event_types = set(WORKFLOW_HANDLERS.keys())

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        handler = find_handler(event.event_type)
        if handler is None:  # cannot happen with interested_event_types, but be safe
            return

        if not event.tenant_id:
            # Every handler filters by tenant; without one we cannot do anything safely.
            logger.error("workflow event without tenant_id, skipping", extra={"event_id": event.event_id})
            WORKFLOW_EVENTS_HANDLED.labels(event.event_type, "skipped_no_tenant").inc()
            return

        context = WorkflowContext(settings=self.settings)
        outcome = await handler(event, connection, context)
        WORKFLOW_EVENTS_HANDLED.labels(event.event_type, outcome).inc()
