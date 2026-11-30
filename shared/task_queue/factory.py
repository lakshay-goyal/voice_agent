"""
FACTORY: the only place that decides which task queue implementation we use.

Change TASK_QUEUE_PROVIDER in .env:
    "redis"  -> RedisTaskQueue (default, survives restarts, shared by all workers)
    "memory" -> InMemoryTaskQueue (tests / quick experiments only)
"""

from shared.config import Settings
from shared.task_queue.base import TaskQueue
from shared.task_queue.in_memory_queue import InMemoryTaskQueue
from shared.task_queue.redis_queue import RedisTaskQueue


def create_task_queue(settings: Settings) -> TaskQueue:
    if settings.task_queue_provider == "redis":
        return RedisTaskQueue(redis_url=settings.redis_url, queue_key=settings.task_queue_key)

    if settings.task_queue_provider == "memory":
        return InMemoryTaskQueue()

    raise ValueError(
        f"Unknown task queue provider: {settings.task_queue_provider!r} (use 'redis' or 'memory')"
    )
