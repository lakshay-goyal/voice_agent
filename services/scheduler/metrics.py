"""
Prometheus metrics for the scheduler (served on its METRICS_PORT, 9108).

Names start with `scheduler_` so they never clash with other services.
"""

from prometheus_client import Counter, Gauge, Histogram

SCHEDULER_JOB_RUNS = Counter(
    "scheduler_job_runs_total",
    "Scheduler job runs, by job and outcome",
    ["job_name", "outcome"],  # outcome: succeeded | failed | already_running
)

SCHEDULER_JOB_DURATION_SECONDS = Histogram(
    "scheduler_job_duration_seconds",
    "How long one scheduler job run took",
    ["job_name"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120),
)

SCHEDULER_DEAD_LETTER_EVENTS_UNREPLAYED = Gauge(
    "scheduler_dead_letter_events_unreplayed",
    "Dead-letter events that nobody replayed yet (set by the dead_letter_alerts job)",
)

SCHEDULER_STUCK_TOOLS_SWEPT = Counter(
    "scheduler_stuck_tools_swept_total",
    "tool_invocations stuck in 'requested' that the sweep marked as failed",
)

SCHEDULER_CALL_JOBS_REQUEUED = Counter(
    "scheduler_call_jobs_requeued_total",
    "Overdue pending call jobs whose call_job.scheduled event was emitted again",
)

SCHEDULER_ALERTS_RAISED = Counter(
    "scheduler_alerts_raised_total",
    "alert.raised events emitted by scheduler jobs",
    ["alert_name"],
)

# Event stream health (set by the event_stream_health job). These names are fixed by
# docs/CONTRACTS.md ("Stream trimming") and used by the ConsumerLagHigh / ConsumerPendingStuck alerts.
EVENT_CONSUMER_LAG = Gauge(
    "event_consumer_lag",
    "Events in the stream a consumer group has not read yet (-1 = Redis cannot tell)",
    ["group"],
)

EVENT_CONSUMER_PENDING = Gauge(
    "event_consumer_pending",
    "Events a consumer group has read but not acknowledged yet (failed ones waiting for a retry)",
    ["group"],
)

EVENT_STREAM_LENGTH = Gauge(
    "event_stream_length",
    "Entries currently kept in the domain event stream",
)

SCHEDULER_EVENT_STREAM_ENTRIES_TRIMMED = Counter(
    "scheduler_event_stream_entries_trimmed_total",
    "Stream entries removed by trim_event_stream (read and acknowledged by every group)",
)

SCHEDULER_RETENTION_ROWS_DELETED = Counter(
    "scheduler_retention_rows_deleted_total",
    "Rows deleted by the retention cleanup job, by table",
    ["table"],
)
