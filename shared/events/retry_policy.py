"""
Consumer retry policy - PURE functions, no Redis, no database.

Why this exists (review finding F15):
    The old consumer retried a failing event INLINE with sleep(1s, 2s, 4s).
    While it slept, every other event of that consumer waited, and a short
    database outage sent perfectly healthy events to the dead letter.

The new idea is "leave it pending and come back later":
    1. A handler fails -> we do NOT acknowledge and do NOT sleep. The message
       stays in the consumer group's PENDING list and the consumer moves on
       to the next message straight away.
    2. Every couple of seconds the consumer looks at the pending list
       (`EventBus.list_pending`). For each entry it asks `decide_pending_action`
       what to do:
          "wait"        -> back-off not over yet, look again later
          "retry"       -> claim it (`EventBus.claim_messages`) and handle it again
          "dead_letter" -> it already had 1 delivery + `max_retries` retries:
                           claim it, save it as a dead letter, acknowledge it
    3. Back-off doubles per delivery: base * 2^(deliveries - 1)
       (base 1s -> wait 1s, 2s, 4s, 8s ...).

A database outage must not use up the deliveries of healthy events. That is not decided
here: the consumer loop looks at nothing (new or pending) while the database is down.

Messages owned by ANOTHER worker might still be in progress over there, so we
only take those after `CRASHED_WORKER_IDLE_SECONDS` (that worker probably
crashed). Our own pending messages are never in progress while we look at the
list, because one worker handles its messages one after another.
"""

from dataclasses import dataclass

# A message another worker has not touched for this long is treated as abandoned.
CRASHED_WORKER_IDLE_SECONDS = 60.0

ACTION_WAIT = "wait"
ACTION_RETRY = "retry"
ACTION_DEAD_LETTER = "dead_letter"


@dataclass
class PendingMessage:
    """One entry of the consumer group's pending list (read but not acknowledged)."""

    message_id: str
    idle_ms: int  # milliseconds since it was last delivered to a worker
    delivery_count: int  # how many times it has been delivered so far (1 = first time)
    consumer_name: str = ""  # the worker that currently owns it ("" when the bus does not know)


def retry_backoff_seconds(delivery_count: int, base_seconds: float) -> float:
    """How long a message must sit idle after delivery number `delivery_count` before we retry it."""
    deliveries = max(delivery_count, 1)
    return base_seconds * (2 ** (deliveries - 1))


def required_idle_seconds(pending: PendingMessage, my_worker_name: str, base_seconds: float) -> float:
    """Back-off for our own messages; for another worker's messages also wait out the crash timeout."""
    backoff_seconds = retry_backoff_seconds(pending.delivery_count, base_seconds)
    owned_by_someone_else = bool(pending.consumer_name) and pending.consumer_name != my_worker_name
    if owned_by_someone_else:
        return max(backoff_seconds, CRASHED_WORKER_IDLE_SECONDS)
    return backoff_seconds


def decide_pending_action(
    pending: PendingMessage, my_worker_name: str, max_retries: int, base_seconds: float
) -> str:
    """
    What to do with one pending message right now: "wait", "retry" or "dead_letter".

    `max_retries` counts RETRIES, so a message is delivered at most
    1 + max_retries times before it goes to the dead letter.
    """
    idle_seconds = pending.idle_ms / 1000
    if idle_seconds < required_idle_seconds(pending, my_worker_name, base_seconds):
        return ACTION_WAIT
    if pending.delivery_count > max_retries:
        return ACTION_DEAD_LETTER
    return ACTION_RETRY
