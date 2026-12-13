"""
Prometheus metrics shared by all services.

Workers call start_metrics_server(port) and Prometheus scrapes
http://<service>:<port>/metrics. The API service exposes /metrics itself.
"""

from prometheus_client import Counter, Histogram, start_http_server

EVENTS_PUBLISHED = Counter(
    "events_published_total",
    "Domain events published to the event bus",
    ["event_type"],
)

EVENTS_CONSUMED = Counter(
    "events_consumed_total",
    "Domain events handled by a consumer",
    ["consumer", "event_type", "outcome"],  # outcome: success | duplicate | skipped | dead_letter | retry
)

EVENT_PROCESSING_SECONDS = Histogram(
    "event_processing_seconds",
    "Time a consumer needed to handle one event",
    ["consumer", "event_type"],
)

EVENT_END_TO_END_SECONDS = Histogram(
    "event_end_to_end_seconds",
    "Time from event creation until a consumer finished it",
    ["consumer", "event_type"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60),
)


def start_metrics_server(port: int) -> None:
    start_http_server(port)
