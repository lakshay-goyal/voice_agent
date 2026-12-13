"""
The CRON TABLE: every scheduler job, how often it runs and what it calls.

This list matches docs/CONTRACTS.md "Scheduler jobs" (+ the two event-stream jobs
of "Batch 2": trim_event_stream, event_stream_health). HTTP jobs
point at the service that owns the work (call dispatcher, billing); the
URLs come from settings so docker-compose can change hosts.
"""

from shared.config import Settings

from services.scheduler.jobs.base import ScheduledJob
from services.scheduler.jobs.dead_letter_alerts import DeadLetterAlertsJob
from services.scheduler.jobs.event_stream_health import EventStreamHealthJob
from services.scheduler.jobs.http_job import HttpTriggerJob
from services.scheduler.jobs.requeue_overdue_jobs import RequeueOverdueJobsJob
from services.scheduler.jobs.retention_cleanup import RetentionCleanupJob
from services.scheduler.jobs.sweep_stuck_tools import SweepStuckToolsJob
from services.scheduler.jobs.trim_event_stream import TrimEventStreamJob


def _join_url(base_url: str, path: str) -> str:
    return base_url.rstrip("/") + path


def build_job_registry(settings: Settings) -> dict[str, ScheduledJob]:
    """Name -> job, in the order of the cron table."""
    dispatcher_url = settings.call_dispatcher_url
    billing_url = settings.billing_url

    jobs: list[ScheduledJob] = [
        HttpTriggerJob(
            name="recover_stuck_jobs",
            interval_seconds=60,
            url=_join_url(dispatcher_url, "/jobs/recover-stuck-jobs"),
            description="claimed jobs: reset and re-schedule at most max_stuck_job_resets times, then give up",
        ),
        HttpTriggerJob(
            name="reconcile_dials",
            interval_seconds=60,
            url=_join_url(dispatcher_url, "/jobs/reconcile-dials"),
            description="'dialing' jobs: ask the voice provider by idempotency key; link the call or redial",
        ),
        HttpTriggerJob(
            name="reconcile_calls",
            interval_seconds=60,
            url=_join_url(dispatcher_url, "/jobs/reconcile-calls"),
            description="provider poll; silent ringing/in_progress/forwarding -> call.failed; ended -> call.report.missing",
        ),
        SweepStuckToolsJob(),
        RequeueOverdueJobsJob(),
        DeadLetterAlertsJob(),
        RetentionCleanupJob(),
        HttpTriggerJob(
            name="close_billing_period",
            interval_seconds=3600,
            url=_join_url(billing_url, "/jobs/close-billing-period"),
            description="finalize ended billing periods and charge their invoices",
            body={"force_current_period": False},
        ),
        HttpTriggerJob(
            name="reconcile_payments",
            interval_seconds=300,
            url=_join_url(billing_url, "/jobs/reconcile-payments"),
            description="retry 'pending' payments with the same idempotency key",
        ),
        TrimEventStreamJob(),
        EventStreamHealthJob(),
        HttpTriggerJob(
            name="sweep_stuck_notifications",
            interval_seconds=60,
            url=_join_url(settings.notification_service_url, "/jobs/sweep-stuck-notifications"),
            description="mark expired sending notifications unknown without resending",
        ),
    ]

    registry: dict[str, ScheduledJob] = {}
    for job in jobs:
        registry[job.name] = job
    return registry
