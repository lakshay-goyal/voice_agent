"""
TaskDeliverer - delivers due tasks to the call dispatcher over HTTP.

This is the "Scheduled HTTP" arrow in the architecture diagram:

    every second:
        take the due tasks from the queue
        POST {CALL_DISPATCHER_URL}/tasks/dial-call-job   (X-Internal-Token)
            2xx       -> done (complete)
            409 / 422 -> the dispatcher says "never going to work" -> done + log
            other / timeout -> retry later with exponential back-off,
                               after TASK_DELIVERY_MAX_ATTEMPTS -> dead-letter list

The dispatcher itself is idempotent (atomic claim), so delivering the same
task twice can never dial twice: the second delivery just gets 409.
"""

import asyncio
import time

import httpx
from opentelemetry import propagate
from opentelemetry.trace import SpanKind

from shared.config import Settings
from shared.task_queue.base import QueuedTask, TaskQueue
from shared.telemetry import extract_trace_context, get_logger, get_tracer
from services.task_queue.commands import DIAL_CALL_JOB_COMMAND
from services.task_queue.metrics import (
    DELIVERY_SECONDS,
    QUEUE_DEPTH,
    TASKS_DELIVERED,
    TASKS_FAILED,
    TASKS_REQUEUED,
)

logger = get_logger(__name__)
tracer = get_tracer(__name__)

TASKS_PER_ROUND = 20  # how many due tasks we take in one go
MAX_DELIVERIES_AT_ONCE = 5  # don't flood the dispatcher
HTTP_TIMEOUT_SECONDS = 30  # a dial includes a provider call (up to ~10s)
ABANDONED_AFTER_SECONDS = 120  # in-flight longer than this -> the worker that took it died
FIRST_RETRY_DELAY_SECONDS = 5
MAX_RETRY_DELAY_SECONDS = 300

# Where each command is delivered (only one command exists today).
COMMAND_PATHS = {DIAL_CALL_JOB_COMMAND: "/tasks/dial-call-job"}

# Outcomes of one delivery
DELIVERED = "delivered"
REJECTED = "rejected"
RETRY = "retry"


def decide_delivery_outcome(status_code: int | None) -> str:
    """
    What to do after one HTTP attempt. `status_code` None = no answer (timeout / network error).

    409 (job not claimable any more) and 422 (bad request) will never succeed,
    so retrying them would only waste time.
    """
    if status_code is None:
        return RETRY
    if 200 <= status_code < 300:
        return DELIVERED
    if status_code in (409, 422):
        return REJECTED
    return RETRY


def retry_delay_seconds(failed_attempts: int) -> float:
    """Exponential back-off: 5s, 10s, 20s, 40s ... but never more than 5 minutes."""
    delay = FIRST_RETRY_DELAY_SECONDS * (2 ** max(failed_attempts - 1, 0))
    return min(delay, MAX_RETRY_DELAY_SECONDS)


class TaskDeliverer:
    """Send due tasks over HTTP and handle retries or exhausted delivery attempts."""

    def __init__(self, settings: Settings, task_queue: TaskQueue):
        self.settings = settings
        self.task_queue = task_queue
        self.http_client = httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS)
        self.limit_concurrency = asyncio.Semaphore(MAX_DELIVERIES_AT_ONCE)
        self.stop_requested = asyncio.Event()

    def stop(self) -> None:
        self.stop_requested.set()

    async def run_forever(self) -> None:
        logger.info("task delivery loop started", extra={"target": self.settings.call_dispatcher_url})
        try:
            while not self.stop_requested.is_set():
                try:
                    await self.deliver_due_tasks()
                except Exception:
                    # Never let one bad round (e.g. Redis restart) kill the worker.
                    logger.exception("task delivery round failed, will try again")
                await self.sleep(self.settings.task_poll_seconds)
        finally:
            await self.http_client.aclose()
            await self.task_queue.close()
        logger.info("task delivery loop stopped")

    async def sleep(self, seconds: float) -> None:
        """Sleep, but wake up immediately when stop() is called."""
        try:
            await asyncio.wait_for(self.stop_requested.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def deliver_due_tasks(self) -> None:
        requeued_count = await self.task_queue.requeue_abandoned(ABANDONED_AFTER_SECONDS)
        if requeued_count:
            TASKS_REQUEUED.inc(requeued_count)
            logger.warning("requeued abandoned in-flight tasks", extra={"task_count": requeued_count})

        tasks = await self.task_queue.take_due_tasks(TASKS_PER_ROUND)
        if tasks:
            deliveries = []
            for task in tasks:
                deliveries.append(self.deliver_with_limit(task))
            await asyncio.gather(*deliveries)

        QUEUE_DEPTH.set(await self.task_queue.size())

    async def deliver_with_limit(self, task: QueuedTask) -> None:
        async with self.limit_concurrency:
            try:
                await self.deliver_one(task)
            except Exception:
                # Task stays in flight; requeue_abandoned() puts it back later.
                logger.exception("could not finish task delivery", extra={"task_id": task.task_id})

    async def deliver_one(self, task: QueuedTask) -> None:
        # Continue the trace of the event that created this task, so Jaeger
        # shows: scheduled -> task queue -> dispatcher -> provider.
        parent_context = extract_trace_context(task.payload.get("trace_context"))
        with tracer.start_as_current_span(
            f"deliver {task.command}",
            context=parent_context,
            kind=SpanKind.PRODUCER,
            attributes={"task.id": task.task_id, "task.attempt": task.attempt, "tenant.id": task.tenant_id},
        ) as span:
            status_code, error_text = await self.send_http_request(task)
            outcome = decide_delivery_outcome(status_code)
            span.set_attribute("task.outcome", outcome)
            if status_code is not None:
                span.set_attribute("http.status_code", status_code)

        log_fields = {
            "task_id": task.task_id,
            "tenant_id": task.tenant_id,
            "call_job_id": task.payload.get("call_job_id"),
            "attempt": task.attempt,
            "status_code": status_code,
        }

        if outcome == DELIVERED:
            await self.task_queue.complete(task.task_id)
            TASKS_DELIVERED.labels(command=task.command).inc()
            logger.info("task delivered", extra=log_fields)
            return

        if outcome == REJECTED:
            await self.task_queue.complete(task.task_id)
            TASKS_FAILED.labels(command=task.command, outcome="rejected").inc()
            logger.warning("task rejected by target, not retrying", extra={**log_fields, "error": error_text})
            return

        failed_attempts = task.attempt + 1
        if failed_attempts >= self.settings.task_delivery_max_attempts:
            await self.task_queue.move_to_dead_letter(task, error_text)
            TASKS_FAILED.labels(command=task.command, outcome="dead_letter").inc()
            logger.error("task moved to dead letter", extra={**log_fields, "error": error_text})
            return

        delay_seconds = retry_delay_seconds(failed_attempts)
        await self.task_queue.retry_later(task, delay_seconds)
        TASKS_FAILED.labels(command=task.command, outcome="retry").inc()
        logger.warning(
            "task delivery failed, will retry",
            extra={**log_fields, "retry_in_seconds": delay_seconds, "error": error_text},
        )

    async def send_http_request(self, task: QueuedTask) -> tuple[int | None, str]:
        """POST the task to its target. Returns (status code or None, short error text)."""
        path = COMMAND_PATHS.get(task.command)
        if path is None:
            return 422, f"unknown command {task.command!r}"

        headers = {"X-Internal-Token": self.settings.internal_api_token}
        propagate.inject(headers)  # W3C traceparent header -> the dispatcher continues our trace
        body = {
            "call_job_id": task.payload.get("call_job_id"),
            "tenant_id": task.tenant_id,
            "correlation_id": task.payload.get("correlation_id"),
        }

        started_at = time.perf_counter()
        try:
            response = await self.http_client.post(
                f"{self.settings.call_dispatcher_url.rstrip('/')}{path}", json=body, headers=headers
            )
        except httpx.HTTPError as error:
            return None, f"{type(error).__name__}: {error}"[:500]
        finally:
            DELIVERY_SECONDS.labels(command=task.command).observe(time.perf_counter() - started_at)

        return response.status_code, response.text[:500]
