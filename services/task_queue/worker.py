"""
TaskQueueWorker - one process that does both halves of "Cloud Tasks":

    1. TaskQueueConsumer : event bus -> delayed task in Redis   ("Enqueue job")
    2. TaskDeliverer     : due task  -> HTTP to the dispatcher  ("Scheduled HTTP")

run_worker() only knows "run_forever()" and "stop()", so this small class
runs both loops side by side and stops both together.
"""

import asyncio

from shared.config import Settings
from shared.database.connection import Database
from shared.events.event_bus import EventBus
from shared.task_queue.factory import create_task_queue
from services.task_queue.consumer import TaskQueueConsumer
from services.task_queue.delivery import TaskDeliverer


class TaskQueueWorker:
    """Run event intake and delayed task delivery together in one worker process."""

    def __init__(self, consumer: TaskQueueConsumer, deliverer: TaskDeliverer):
        self.consumer = consumer
        self.deliverer = deliverer

    async def run_forever(self) -> None:
        await asyncio.gather(self.consumer.run_forever(), self.deliverer.run_forever())

    def stop(self) -> None:
        self.consumer.stop()
        self.deliverer.stop()


def create_task_queue_worker(database: Database, event_bus: EventBus, settings: Settings) -> TaskQueueWorker:
    """FACTORY: both halves share ONE task queue object."""
    task_queue = create_task_queue(settings)
    return TaskQueueWorker(
        consumer=TaskQueueConsumer(database, event_bus, settings, task_queue),
        deliverer=TaskDeliverer(settings, task_queue),
    )
