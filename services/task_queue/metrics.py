"""
Prometheus metrics that only the task-queue worker uses.

Every name starts with "task_queue_" so it never clashes with another service.
"""

from prometheus_client import Counter, Gauge, Histogram

TASKS_ENQUEUED = Counter(
    "task_queue_tasks_enqueued_total",
    "Tasks put on the delayed queue",
    ["command", "result"],  # result: queued | duplicate
)

TASKS_DELIVERED = Counter(
    "task_queue_tasks_delivered_total",
    "Tasks the target service accepted (HTTP 2xx)",
    ["command"],
)

TASKS_FAILED = Counter(
    "task_queue_tasks_failed_total",
    "Task deliveries that did not succeed",
    ["command", "outcome"],  # outcome: retry | rejected (409/422, not retried) | dead_letter
)

QUEUE_DEPTH = Gauge(
    "task_queue_depth",
    "Tasks waiting in the delayed queue (not yet due, or due and not yet taken)",
)

DELIVERY_SECONDS = Histogram(
    "task_queue_delivery_seconds",
    "How long one HTTP delivery took",
    ["command"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)

TASKS_REQUEUED = Counter(
    "task_queue_tasks_requeued_total",
    "In-flight tasks put back because the worker that took them never finished",
)
