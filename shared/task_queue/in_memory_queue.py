"""
InMemoryTaskQueue - a task queue that lives in a Python dict.

Used by unit tests (no Redis needed). It follows exactly the same rules as
the Redis version, so tests written against it describe the real behaviour.
Not for production: tasks are lost when the process stops.
"""

from datetime import timedelta

from shared.task_queue.base import QueuedTask, TaskQueue, utc_now


class InMemoryTaskQueue(TaskQueue):
    """Keep delayed tasks and delivery state in memory for tests without Redis."""

    def __init__(self) -> None:
        self.scheduled_tasks: dict[str, QueuedTask] = {}  # waiting for their deliver_at
        self.in_flight_tasks: dict[str, QueuedTask] = {}  # taken by a worker, not finished yet
        self.taken_at: dict[str, float] = {}  # task_id -> epoch seconds when taken
        self.dead_letters: list[dict] = []

    async def enqueue(self, task: QueuedTask) -> bool:
        already_known = task.task_id in self.scheduled_tasks or task.task_id in self.in_flight_tasks
        if already_known:
            return False
        self.scheduled_tasks[task.task_id] = task
        return True

    async def take_due_tasks(self, limit: int) -> list[QueuedTask]:
        # There is no "await" inside this method, so nothing else can run in
        # between: the asyncio event loop makes this atomic for us.
        now = utc_now()
        due_tasks = [task for task in self.scheduled_tasks.values() if task.is_due(now)]
        due_tasks.sort(key=lambda task: task.deliver_at)

        taken_tasks = []
        for task in due_tasks[:limit]:
            del self.scheduled_tasks[task.task_id]
            self.in_flight_tasks[task.task_id] = task
            self.taken_at[task.task_id] = now.timestamp()
            taken_tasks.append(task)
        return taken_tasks

    async def complete(self, task_id: str) -> None:
        self.in_flight_tasks.pop(task_id, None)
        self.taken_at.pop(task_id, None)
        self.scheduled_tasks.pop(task_id, None)

    async def retry_later(self, task: QueuedTask, delay_seconds: float) -> None:
        retried_task = task.model_copy(
            update={"attempt": task.attempt + 1, "deliver_at": utc_now() + timedelta(seconds=delay_seconds)}
        )
        self.in_flight_tasks.pop(task.task_id, None)
        self.taken_at.pop(task.task_id, None)
        self.scheduled_tasks[task.task_id] = retried_task

    async def move_to_dead_letter(self, task: QueuedTask, error: str) -> None:
        self.dead_letters.append({"task": task.model_dump(mode="json"), "error": error})
        await self.complete(task.task_id)

    async def requeue_abandoned(self, older_than_seconds: float) -> int:
        oldest_allowed = utc_now().timestamp() - older_than_seconds
        abandoned_ids = [task_id for task_id, taken in self.taken_at.items() if taken < oldest_allowed]
        for task_id in abandoned_ids:
            task = self.in_flight_tasks.pop(task_id)
            del self.taken_at[task_id]
            self.scheduled_tasks[task_id] = task
        return len(abandoned_ids)

    async def size(self) -> int:
        return len(self.scheduled_tasks)

    async def close(self) -> None:
        return None
