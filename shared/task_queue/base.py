"""
The TaskQueue interface - our local stand-in for Google "Cloud Tasks".

Why do we need it?
    A call job has a `scheduled_at` time ("call the customer at 15:00").
    Somebody has to remember that and poke the call dispatcher at the right
    moment. That "somebody" is a delayed task queue:

        enqueue(task with deliver_at=15:00)   ->   at 15:00 take_due_tasks()
        -> deliver it by HTTP                  ->   complete() / retry_later()

The rest of the code only depends on this small interface, so the Redis
implementation could be swapped for real Cloud Tasks later without touching
the task-queue worker (Dependency Inversion - the "D" in SOLID).

Idempotency: `task_id` is chosen by the caller and is deterministic
(e.g. "dial:<call_job_id>:<scheduled_at>"). Enqueuing the same task_id twice
while it is still waiting does nothing the second time.
"""

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


class QueuedTask(BaseModel):
    """One delayed command, e.g. "dial call job X at 15:00"."""

    task_id: str                                  # deterministic -> duplicates are ignored
    command: str                                  # what to do, e.g. "dial_call_job"
    payload: dict[str, Any] = Field(default_factory=dict)
    deliver_at: datetime                          # not before this moment (timezone-aware, UTC)
    attempt: int = 0                              # failed delivery attempts so far
    tenant_id: str                                # every task belongs to one tenant

    def deliver_at_epoch_seconds(self) -> float:
        """The sorted-set score: seconds since 1970 (works for any timezone)."""
        return self.deliver_at.timestamp()

    def is_due(self, now: datetime) -> bool:
        return self.deliver_at <= now


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TaskQueue(ABC):
    """What every task queue implementation must be able to do."""

    @abstractmethod
    async def enqueue(self, task: QueuedTask) -> bool:
        """Add a task. Returns False (and changes nothing) if `task.task_id` is already queued."""

    @abstractmethod
    async def take_due_tasks(self, limit: int) -> list[QueuedTask]:
        """
        Atomically take up to `limit` tasks whose deliver_at has passed.

        "Atomically" means: if two workers call this at the same time, each
        task is handed to only ONE of them. Taken tasks are "in flight" until
        `complete()` or `retry_later()` is called.
        """

    @abstractmethod
    async def complete(self, task_id: str) -> None:
        """The task is done (delivered, or permanently rejected): forget it."""

    @abstractmethod
    async def retry_later(self, task: QueuedTask, delay_seconds: float) -> None:
        """Delivery failed: put the task back, due again in `delay_seconds`, with attempt + 1."""

    @abstractmethod
    async def move_to_dead_letter(self, task: QueuedTask, error: str) -> None:
        """We gave up on this task: keep it in a dead-letter list for humans, then forget it."""

    @abstractmethod
    async def requeue_abandoned(self, older_than_seconds: float) -> int:
        """
        Put in-flight tasks back on the schedule if a worker took them long ago
        and never finished them (the worker probably crashed). Returns how many.
        """

    @abstractmethod
    async def size(self) -> int:
        """How many tasks are waiting to be delivered (for the queue-depth gauge)."""

    @abstractmethod
    async def close(self) -> None:
        """Release connections."""
