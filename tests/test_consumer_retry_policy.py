"""Pure-logic tests for the non-blocking consumer retry policy (shared/events/retry_policy.py)."""

from shared.events.retry_policy import (
    ACTION_DEAD_LETTER,
    ACTION_RETRY,
    ACTION_WAIT,
    CRASHED_WORKER_IDLE_SECONDS,
    PendingMessage,
    decide_pending_action,
    required_idle_seconds,
    retry_backoff_seconds,
)

ME = "audit-writer-host-a"
OTHER = "audit-writer-host-b"


def pending(idle_seconds: float, delivery_count: int, owner: str = ME) -> PendingMessage:
    return PendingMessage(
        message_id="1-0", idle_ms=int(idle_seconds * 1000), delivery_count=delivery_count, consumer_name=owner
    )


def test_backoff_doubles_per_delivery():
    assert retry_backoff_seconds(1, 1.0) == 1.0
    assert retry_backoff_seconds(2, 1.0) == 2.0
    assert retry_backoff_seconds(3, 1.0) == 4.0
    assert retry_backoff_seconds(4, 0.5) == 4.0
    # a nonsense count never gives a negative exponent
    assert retry_backoff_seconds(0, 1.0) == 1.0


def test_wait_until_backoff_is_over():
    assert decide_pending_action(pending(0.5, 1), ME, max_retries=3, base_seconds=1.0) == ACTION_WAIT
    assert decide_pending_action(pending(1.0, 1), ME, max_retries=3, base_seconds=1.0) == ACTION_RETRY
    assert decide_pending_action(pending(3.9, 3), ME, max_retries=3, base_seconds=1.0) == ACTION_WAIT
    assert decide_pending_action(pending(4.0, 3), ME, max_retries=3, base_seconds=1.0) == ACTION_RETRY


def test_dead_letter_after_first_delivery_plus_max_retries():
    # max_retries=3 -> deliveries 1..4 are allowed; the 4th failure goes to the dead letter
    assert decide_pending_action(pending(8.0, 4), ME, max_retries=3, base_seconds=1.0) == ACTION_DEAD_LETTER
    # ...but only once its back-off is over too
    assert decide_pending_action(pending(7.0, 4), ME, max_retries=3, base_seconds=1.0) == ACTION_WAIT
    # max_retries=0 -> no retry at all
    assert decide_pending_action(pending(1.0, 1), ME, max_retries=0, base_seconds=1.0) == ACTION_DEAD_LETTER


def test_other_workers_messages_wait_for_the_crash_timeout():
    message = pending(5.0, 1, owner=OTHER)
    assert required_idle_seconds(message, ME, 1.0) == CRASHED_WORKER_IDLE_SECONDS
    assert decide_pending_action(message, ME, max_retries=3, base_seconds=1.0) == ACTION_WAIT
    abandoned = pending(CRASHED_WORKER_IDLE_SECONDS, 1, owner=OTHER)
    assert decide_pending_action(abandoned, ME, max_retries=3, base_seconds=1.0) == ACTION_RETRY


def test_unknown_owner_counts_as_ours():
    # Pub/Sub adapter: only this process can see its held messages
    assert required_idle_seconds(pending(0, 2, owner=""), ME, 1.0) == 2.0
