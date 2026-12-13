"""
Prometheus metrics that only the outbox relay uses.

The most important one is OUTBOX_UNPUBLISHED_ROWS ("outbox lag"):
if it keeps growing, events are stuck and other services stop hearing news.
"""

from prometheus_client import Counter, Gauge

OUTBOX_UNPUBLISHED_ROWS = Gauge(
    "outbox_unpublished_rows",
    "Outbox rows that are saved but not yet published (outbox lag)",
)

OUTBOX_EVENTS_RELAYED = Counter(
    "outbox_events_relayed_total",
    "Outbox rows the relay tried to publish",
    ["outcome"],  # outcome: published | failed
)

OUTBOX_ROWS_CLEANED = Counter(
    "outbox_rows_cleaned_total",
    "Old, already published outbox rows deleted by the cleanup task",
)

OUTBOX_EVENTS_QUARANTINED = Counter(
    "outbox_events_quarantined_total",
    "Poison outbox rows moved to dead_letter_events after too many failed publish attempts",
)

OUTBOX_QUARANTINED_ROWS = Gauge(
    "outbox_quarantined_rows",
    "Outbox rows that are quarantined (never published, waiting for an operator)",
)
