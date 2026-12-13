"""
Unit tests for the delayed task queue ("Cloud Tasks") and the task-queue worker logic.

The Redis test runs only if Redis is reachable at localhost:6390 (docker compose);
otherwise it is skipped, so the suite never needs Docker.
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from shared.events.domain_event import DomainEvent
from shared.events.event_types import EventType
from shared.task_queue.base import QueuedTask
from shared.task_queue.in_memory_queue import InMemoryTaskQueue
from shared.task_queue.redis_queue import RedisTaskQueue
from shared.tenancy import DEFAULT_TENANT_ID
from services.task_queue.commands import build_dial_task
from services.task_queue.delivery import (
    DELIVERED,
    REJECTED,
    RETRY,
    decide_delivery_outcome,
    retry_delay_seconds,
)

REDIS_TEST_URL = "redis://localhost:6390/0"


def make_task(task_id: str, seconds_from_now: float) -> QueuedTask:
    return QueuedTask(
        task_id=task_id,
        command="dial_call_job",
        payload={"call_job_id": task_id},
        deliver_at=datetime.now(timezone.utc) + timedelta(seconds=seconds_from_now),
        tenant_id=DEFAULT_TENANT_ID,
    )


async def check_queue_rules(queue) -> None:
    """The same rules for every implementation."""
    # idempotent enqueue
    assert await queue.enqueue(make_task("due-1", -5)) is True
    assert await queue.enqueue(make_task("due-1", -5)) is False
    assert await queue.enqueue(make_task("later", 3600)) is True
    assert await queue.size() == 2

    # only due tasks are taken, and only once
    taken = await queue.take_due_tasks(10)
    assert [task.task_id for task in taken] == ["due-1"]
    assert await queue.take_due_tasks(10) == []

    # an in-flight task is still "known" -> no duplicate while it is being delivered
    assert await queue.enqueue(make_task("due-1", -5)) is False

    # retry_later puts it back with attempt + 1
    await queue.retry_later(taken[0], delay_seconds=0)
    retried = await queue.take_due_tasks(10)
    assert retried[0].attempt == 1

    # complete forgets it -> the same id can be queued again later
    await queue.complete("due-1")
    assert await queue.enqueue(make_task("due-1", -5)) is True

    # a task taken long ago and never finished goes back on the schedule
    await queue.take_due_tasks(10)
    assert await queue.requeue_abandoned(older_than_seconds=-1) == 1
    abandoned = await queue.take_due_tasks(10)
    assert [task.task_id for task in abandoned] == ["due-1"]

    # dead letter removes the task
    await queue.move_to_dead_letter(abandoned[0], "gave up")
    assert await queue.enqueue(make_task("due-1", 3600)) is True


def test_in_memory_queue_follows_the_rules():
    asyncio.run(check_queue_rules(InMemoryTaskQueue()))


def test_two_workers_never_take_the_same_task():
    async def scenario() -> None:
        queue = InMemoryTaskQueue()
        for number in range(20):
            await queue.enqueue(make_task(f"task-{number}", -1))
        first, second = await asyncio.gather(queue.take_due_tasks(15), queue.take_due_tasks(15))
        first_ids = {task.task_id for task in first}
        second_ids = {task.task_id for task in second}
        assert first_ids.isdisjoint(second_ids)
        assert len(first_ids | second_ids) == 20

    asyncio.run(scenario())


def redis_is_reachable() -> bool:
    import redis

    try:
        return bool(redis.Redis.from_url(REDIS_TEST_URL, socket_connect_timeout=0.5).ping())
    except Exception:
        return False


@pytest.mark.skipif(not redis_is_reachable(), reason="Redis is not running at localhost:6390")
def test_redis_queue_follows_the_rules_and_never_double_takes():
    async def scenario() -> None:
        unique_key = f"test-task-queue-{uuid.uuid4()}"
        queue = RedisTaskQueue(REDIS_TEST_URL, unique_key)
        try:
            await check_queue_rules(queue)
            assert await queue.dead_letter_count() == 1

            for number in range(30):
                await queue.enqueue(make_task(f"race-{number}", -1))
            second_queue = RedisTaskQueue(REDIS_TEST_URL, unique_key)  # a "second worker"
            first, second = await asyncio.gather(queue.take_due_tasks(30), second_queue.take_due_tasks(30))
            await second_queue.close()
            first_ids = {task.task_id for task in first}
            second_ids = {task.task_id for task in second}
            assert first_ids.isdisjoint(second_ids)
            assert len(first_ids | second_ids) == 30
        finally:
            await queue.client.delete(
                queue.scheduled_key, queue.bodies_key, queue.in_flight_key, queue.dead_letter_key
            )
            await queue.close()

    asyncio.run(scenario())


# ----------------------------------------------------------------------
# Task-queue worker logic
# ----------------------------------------------------------------------
def make_event(event_type: str, payload: dict) -> DomainEvent:
    return DomainEvent(
        event_type=event_type, tenant_id=DEFAULT_TENANT_ID, source_service="test", payload=payload
    )


def test_scheduled_event_becomes_a_deterministic_task():
    event = make_event(
        EventType.CALL_JOB_SCHEDULED,
        {
            "call_job_id": "job-1",
            "scheduled_at": "2026-03-10T15:00:00+01:00",
            "customer_id": "c",
            "reason": "r",
        },
    )
    task = build_dial_task(event)
    assert task.task_id == "dial:job-1:2026-03-10T14:00:00+00:00"
    assert task.deliver_at == datetime(2026, 3, 10, 14, 0, tzinfo=timezone.utc)
    assert task.payload["tenant_id"] == DEFAULT_TENANT_ID
    assert task.tenant_id == DEFAULT_TENANT_ID
    # the same event again -> the same task id (idempotent)
    assert build_dial_task(event).task_id == task.task_id


def test_deferred_and_retrying_failed_events_use_next_attempt_at():
    deferred = make_event(
        EventType.CALL_JOB_DEFERRED,
        {
            "call_job_id": "job-1",
            "reason": "outside_calling_hours",
            "next_attempt_at": "2026-03-11T09:00:00+00:00",
        },
    )
    assert build_dial_task(deferred).deliver_at == datetime(2026, 3, 11, 9, 0, tzinfo=timezone.utc)

    retrying = make_event(
        EventType.CALL_JOB_FAILED,
        {"call_job_id": "job-1", "will_retry": True, "next_attempt_at": "2026-03-11T09:01:00+00:00"},
    )
    assert build_dial_task(retrying).deliver_at == datetime(2026, 3, 11, 9, 1, tzinfo=timezone.utc)


def test_final_failure_creates_no_task():
    final = make_event(
        EventType.CALL_JOB_FAILED, {"call_job_id": "job-1", "will_retry": False, "next_attempt_at": None}
    )
    assert build_dial_task(final) is None


def test_delivery_outcomes():
    assert decide_delivery_outcome(200) == DELIVERED
    assert decide_delivery_outcome(202) == DELIVERED
    assert decide_delivery_outcome(409) == REJECTED
    assert decide_delivery_outcome(422) == REJECTED
    assert decide_delivery_outcome(500) == RETRY
    assert decide_delivery_outcome(401) == RETRY
    assert decide_delivery_outcome(None) == RETRY


def test_retry_delay_grows_but_is_capped():
    assert [retry_delay_seconds(attempt) for attempt in (1, 2, 3, 4)] == [5, 10, 20, 40]
    assert retry_delay_seconds(20) == 300
