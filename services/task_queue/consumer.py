"""
TaskQueueConsumer - listens to call-job events and puts delayed tasks on the queue.

This is the "Enqueue job" arrow in the architecture diagram.

Note: the task goes to REDIS, not to the database, so it is not part of the
consumer's database transaction. That is fine because:
    - the task_id is deterministic, so enqueuing twice is harmless
    - if Redis fails we raise -> the transaction (processed_events row) rolls
      back -> the event is retried
    - the scheduler's `requeue_overdue_jobs` job re-emits `call_job.scheduled`
      for pending jobs that are overdue (safety net if a task is ever lost)
"""

import asyncpg

from shared.config import Settings
from shared.database.connection import Database
from shared.events.base_consumer import BaseEventConsumer
from shared.events.domain_event import DomainEvent
from shared.events.event_bus import EventBus
from shared.events.event_types import EventType
from shared.task_queue.base import TaskQueue
from shared.telemetry import get_logger
from services.task_queue.commands import build_dial_task
from services.task_queue.metrics import TASKS_ENQUEUED

logger = get_logger(__name__)


class TaskQueueConsumer(BaseEventConsumer):
    """Turn call-job events into delayed tasks for the dispatcher."""

    consumer_name = "task-queue"
    interested_event_types = {
        EventType.CALL_JOB_SCHEDULED,
        EventType.CALL_JOB_DEFERRED,
        EventType.CALL_JOB_FAILED,  # only will_retry=true creates a task (see commands.py)
    }

    def __init__(self, database: Database, event_bus: EventBus, settings: Settings, task_queue: TaskQueue):
        super().__init__(database, event_bus, settings)
        self.task_queue = task_queue

    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None:
        task = build_dial_task(event)
        if task is None:
            logger.info(
                "event needs no task",
                extra={"event_id": event.event_id, "event_type": event.event_type},
            )
            return

        was_queued = await self.task_queue.enqueue(task)
        TASKS_ENQUEUED.labels(command=task.command, result="queued" if was_queued else "duplicate").inc()
        logger.info(
            "task enqueued" if was_queued else "task already queued",
            extra={
                "task_id": task.task_id,
                "tenant_id": task.tenant_id,
                "call_job_id": task.payload["call_job_id"],
                "deliver_at": task.deliver_at.isoformat(),
                "event_type": event.event_type,
            },
        )
