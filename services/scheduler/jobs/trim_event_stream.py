"""
trim_event_stream - keep the event stream from growing forever, WITHOUT losing events.

`publish` no longer cuts the stream with MAXLEN (review finding F16: a consumer
group that was down lost its unread events). Instead, every minute this job
asks the event bus to delete only the entries that EVERY consumer group has
read AND acknowledged (`EventBus.trim_acknowledged` -> `XTRIM MINID`, rules in
shared/events/stream_trim.py). A group that is down simply holds the trim
back; the `ConsumerLagHigh` alert tells a human about it.
"""

from shared.telemetry import get_logger

from services.scheduler.jobs.base import JobContext, ScheduledJob
from services.scheduler.metrics import SCHEDULER_EVENT_STREAM_ENTRIES_TRIMMED

logger = get_logger(__name__)


class TrimEventStreamJob(ScheduledJob):
    """Remove acknowledged stream entries while preserving events consumers need."""

    name = "trim_event_stream"
    interval_seconds = 60
    kind = "event_bus"
    description = "XTRIM MINID: delete stream entries every consumer group has read AND acknowledged"

    async def run(self, context: JobContext) -> dict:
        if context.event_bus is None:
            raise RuntimeError("trim_event_stream needs the event bus in the job context")
        deleted_count = await context.event_bus.trim_acknowledged()
        SCHEDULER_EVENT_STREAM_ENTRIES_TRIMMED.inc(deleted_count)
        return {"deleted_count": deleted_count}
