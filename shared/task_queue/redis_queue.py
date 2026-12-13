"""
RedisTaskQueue - delayed tasks stored in Redis (our local "Cloud Tasks").

Redis keys (with the default key "task-queue"):

    task-queue            SORTED SET  task_id -> deliver_at (epoch seconds)   = waiting tasks
    task-queue:tasks      HASH        task_id -> task JSON                     = task bodies
    task-queue:in-flight  SORTED SET  task_id -> time it was taken             = being delivered
    task-queue:dead       LIST        JSON of tasks we gave up on              = dead-letter queue

Why a sorted set? "Give me every task with deliver_at <= now" is a single
ZRANGEBYSCORE call, and it stays fast with millions of tasks.

Two tiny Lua scripts make the multi-step changes ATOMIC (Redis runs a Lua
script as one uninterruptible step), so two workers can never take the same
task and a crash can never leave half a task behind.
"""

import json
from datetime import timedelta

import redis.asyncio as redis

from shared.task_queue.base import QueuedTask, TaskQueue, utc_now

# Save the body only if the task is new, and only then put it on the schedule.
# KEYS[1] = scheduled sorted set, KEYS[2] = bodies hash
# ARGV[1] = task_id, ARGV[2] = deliver_at score, ARGV[3] = task JSON
ENQUEUE_IF_NEW_SCRIPT = """
if redis.call('HSETNX', KEYS[2], ARGV[1], ARGV[3]) == 1 then
    redis.call('ZADD', KEYS[1], ARGV[2], ARGV[1])
    return 1
end
return 0
"""

# Move one task id from one sorted set to another. Returns 1 only for the ONE
# caller whose ZREM actually removed it -> that caller "owns" the task now.
# KEYS[1] = from sorted set, KEYS[2] = to sorted set
# ARGV[1] = task_id, ARGV[2] = new score
MOVE_TASK_SCRIPT = """
if redis.call('ZREM', KEYS[1], ARGV[1]) == 1 then
    redis.call('ZADD', KEYS[2], ARGV[2], ARGV[1])
    return 1
end
return 0
"""

MAX_DEAD_LETTERS_KEPT = 10_000


class RedisTaskQueue(TaskQueue):
    """Store delayed tasks in Redis and coordinate delivery across workers."""

    def __init__(self, redis_url: str, queue_key: str):
        self.client = redis.from_url(redis_url, decode_responses=True)
        self.scheduled_key = queue_key
        self.bodies_key = f"{queue_key}:tasks"
        self.in_flight_key = f"{queue_key}:in-flight"
        self.dead_letter_key = f"{queue_key}:dead"
        self.enqueue_if_new = self.client.register_script(ENQUEUE_IF_NEW_SCRIPT)
        self.move_task = self.client.register_script(MOVE_TASK_SCRIPT)

    async def enqueue(self, task: QueuedTask) -> bool:
        was_added = await self.enqueue_if_new(
            keys=[self.scheduled_key, self.bodies_key],
            args=[task.task_id, task.deliver_at_epoch_seconds(), task.model_dump_json()],
        )
        return was_added == 1

    async def take_due_tasks(self, limit: int) -> list[QueuedTask]:
        now_seconds = utc_now().timestamp()
        due_task_ids = await self.client.zrangebyscore(
            self.scheduled_key, "-inf", now_seconds, start=0, num=limit
        )

        taken_tasks = []
        for task_id in due_task_ids:
            # Another worker may have taken this id a moment ago -> skip it.
            we_own_it = await self.move_task(
                keys=[self.scheduled_key, self.in_flight_key], args=[task_id, now_seconds]
            )
            if we_own_it != 1:
                continue

            raw_task = await self.client.hget(self.bodies_key, task_id)
            if raw_task is None:
                # Should not happen; clean up so the id does not hang around forever.
                await self.client.zrem(self.in_flight_key, task_id)
                continue
            taken_tasks.append(QueuedTask.model_validate_json(raw_task))
        return taken_tasks

    async def complete(self, task_id: str) -> None:
        async with self.client.pipeline(transaction=True) as pipeline:
            pipeline.zrem(self.in_flight_key, task_id)
            pipeline.zrem(self.scheduled_key, task_id)
            pipeline.hdel(self.bodies_key, task_id)
            await pipeline.execute()

    async def retry_later(self, task: QueuedTask, delay_seconds: float) -> None:
        retried_task = task.model_copy(
            update={"attempt": task.attempt + 1, "deliver_at": utc_now() + timedelta(seconds=delay_seconds)}
        )
        async with self.client.pipeline(transaction=True) as pipeline:
            pipeline.hset(self.bodies_key, task.task_id, retried_task.model_dump_json())
            pipeline.zrem(self.in_flight_key, task.task_id)
            pipeline.zadd(self.scheduled_key, {task.task_id: retried_task.deliver_at_epoch_seconds()})
            await pipeline.execute()

    async def move_to_dead_letter(self, task: QueuedTask, error: str) -> None:
        dead_letter = {
            "task": task.model_dump(mode="json"),
            "error": error[:1000],
            "failed_at": utc_now().isoformat(),
        }
        async with self.client.pipeline(transaction=True) as pipeline:
            pipeline.lpush(self.dead_letter_key, json.dumps(dead_letter))
            pipeline.ltrim(self.dead_letter_key, 0, MAX_DEAD_LETTERS_KEPT - 1)
            await pipeline.execute()
        await self.complete(task.task_id)

    async def requeue_abandoned(self, older_than_seconds: float) -> int:
        now_seconds = utc_now().timestamp()
        abandoned_ids = await self.client.zrangebyscore(
            self.in_flight_key, "-inf", now_seconds - older_than_seconds, start=0, num=100
        )
        requeued_count = 0
        for task_id in abandoned_ids:
            moved = await self.move_task(
                keys=[self.in_flight_key, self.scheduled_key], args=[task_id, now_seconds]
            )
            if moved == 1:
                requeued_count += 1
        return requeued_count

    async def size(self) -> int:
        return await self.client.zcard(self.scheduled_key)

    async def dead_letter_count(self) -> int:
        return await self.client.llen(self.dead_letter_key)

    async def close(self) -> None:
        await self.client.aclose()
