"""
Decision rules for "poison" outbox rows (pure functions, easy to unit test).

A poison row is an outbox row that can never be published, for example a
broken envelope that does not parse any more. Before this module existed the
relay silently skipped such rows forever (README section 7, "poison outbox
rows"). Now:

    1. every failed publish increments `attempts` and stamps `last_attempt_at`
    2. the next attempt waits a little longer (exponential back-off), so a
       short Redis outage does NOT burn all attempts in a few seconds
    3. after MAX_PUBLISH_ATTEMPTS failures the row is QUARANTINED: it is copied
       to `dead_letter_events` (consumer 'outbox-relay') where an operator can
       see it, get alerted (scheduler job `dead_letter_alerts`) and replay it.
"""

# After this many failed publish attempts a row is quarantined.
MAX_PUBLISH_ATTEMPTS = 10

# Back-off between attempts: 2, 4, 8 ... seconds, but never more than 5 minutes.
# With 10 attempts a row is retried for roughly 13 minutes before quarantine.
MAX_RETRY_DELAY_SECONDS = 300

# The consumer name used for dead letters that come from the relay itself.
OUTBOX_RELAY_CONSUMER_NAME = "outbox-relay"


def retry_delay_seconds(failed_attempts: int) -> int:
    """
    How long to wait after `failed_attempts` failures before trying again.

    The relay's SQL uses the same formula:
        LEAST(power(2, attempts), MAX_RETRY_DELAY_SECONDS)
    """
    if failed_attempts <= 0:
        return 0
    if failed_attempts >= 9:   # 2 ** 9 = 512 is already above the cap
        return MAX_RETRY_DELAY_SECONDS
    return min(2 ** failed_attempts, MAX_RETRY_DELAY_SECONDS)


def should_quarantine(failed_attempts_including_this_one: int) -> bool:
    """True when this failure was the last allowed attempt."""
    return failed_attempts_including_this_one >= MAX_PUBLISH_ATTEMPTS


def build_quarantine_error_message(failed_attempts: int, last_error: str) -> str:
    """The text stored in dead_letter_events.error_message (kept short)."""
    short_error = last_error[:900]
    return f"outbox row quarantined after {failed_attempts} failed publish attempts: {short_error}"
