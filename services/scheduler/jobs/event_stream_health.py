"""
event_stream_health - publish consumer lag + pending counts as Prometheus gauges.

Every 15 seconds:
    event_consumer_lag{group}      events the group has not read yet
    event_consumer_pending{group}  events read but not acknowledged (failed, waiting for a retry)
    event_stream_length            entries kept in the stream

Alerts (infra/prometheus/alert_rules.yml): `ConsumerLagHigh` (a consumer is
down or too slow) and `ConsumerPendingStuck` (events keep failing).

Redis cannot always compute a group's lag (for example after entries were
deleted with XDEL); then the gauge is set to -1 ("unknown") so it shows up on
the dashboard without firing the lag alert.
"""

from shared.events.event_bus import GroupHealth
from shared.telemetry import get_logger

from services.scheduler.jobs.base import JobContext, ScheduledJob
from services.scheduler.metrics import EVENT_CONSUMER_LAG, EVENT_CONSUMER_PENDING, EVENT_STREAM_LENGTH

logger = get_logger(__name__)

UNKNOWN_LAG = -1


def lag_gauge_value(group_health: GroupHealth) -> int:
    """The number to put in event_consumer_lag (-1 when the bus cannot tell)."""
    if group_health.lag is None:
        return UNKNOWN_LAG
    return group_health.lag


class EventStreamHealthJob(ScheduledJob):
    """Publish event consumer lag and pending counts for monitoring."""

    name = "event_stream_health"
    interval_seconds = 15
    kind = "event_bus"
    description = "gauges event_consumer_lag / event_consumer_pending per group + event_stream_length"

    async def run(self, context: JobContext) -> dict:
        if context.event_bus is None:
            raise RuntimeError("event_stream_health needs the event bus in the job context")

        groups = await context.event_bus.stream_health()
        for group_health in groups:
            EVENT_CONSUMER_LAG.labels(group=group_health.group).set(lag_gauge_value(group_health))
            EVENT_CONSUMER_PENDING.labels(group=group_health.group).set(group_health.pending)

        stream_length = await context.event_bus.stream_length()
        if stream_length is not None:
            EVENT_STREAM_LENGTH.set(stream_length)

        return {
            "stream_length": stream_length,
            "groups": {group.group: {"lag": group.lag, "pending": group.pending} for group in groups},
        }
