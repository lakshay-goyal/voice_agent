"""Pure decision logic for poison outbox rows (services/outbox_relay/quarantine.py)."""

from services.outbox_relay.quarantine import (
    MAX_PUBLISH_ATTEMPTS,
    MAX_RETRY_DELAY_SECONDS,
    OUTBOX_RELAY_CONSUMER_NAME,
    build_quarantine_error_message,
    retry_delay_seconds,
    should_quarantine,
)


def test_quarantine_after_ten_failures():
    assert MAX_PUBLISH_ATTEMPTS == 10
    for attempts in range(1, 10):
        assert not should_quarantine(attempts)
    assert should_quarantine(10)
    assert should_quarantine(11)   # rows that were already past the limit before migration 007


def test_retry_delay_grows_and_is_capped():
    assert retry_delay_seconds(0) == 0
    assert retry_delay_seconds(1) == 2
    assert retry_delay_seconds(2) == 4
    assert retry_delay_seconds(8) == 256
    assert retry_delay_seconds(9) == MAX_RETRY_DELAY_SECONDS
    assert retry_delay_seconds(50) == MAX_RETRY_DELAY_SECONDS


def test_total_retry_window_survives_a_short_outage():
    # The relay must keep trying for minutes, not seconds, before quarantining.
    total_wait = sum(retry_delay_seconds(attempt) for attempt in range(1, MAX_PUBLISH_ATTEMPTS))
    assert total_wait >= 10 * 60


def test_quarantine_error_message_is_short_and_explains():
    message = build_quarantine_error_message(10, "x" * 5000)
    assert message.startswith("outbox row quarantined after 10 failed publish attempts")
    assert len(message) < 1000
    assert OUTBOX_RELAY_CONSUMER_NAME == "outbox-relay"
