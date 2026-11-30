"""
requeue_overdue_jobs - safety net for the task queue ("Cloud Tasks").

Normally: `call_job.scheduled` -> task queue -> dispatcher at scheduled_at.
If that command got lost (task queue crashed, Redis flushed ...), a job would
stay 'pending' forever. This job finds pending jobs more than 2 minutes past
their scheduled time and emits `call_job.scheduled` AGAIN with exactly the
same payload. The task queue dedupes by task_id
("dial:<call_job_id>:<scheduled_at>"), so a command that is still queued is
not doubled; the dispatcher's atomic claim prevents double dials anyway.
"""

import asyncpg

from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger, get_tracer

from services.scheduler import repository
from services.scheduler.jobs.base import SOURCE_SERVICE_NAME, JobContext, ScheduledJob
from services.scheduler.metrics import SCHEDULER_CALL_JOBS_REQUEUED

logger = get_logger(__name__)
tracer = get_tracer(__name__)

OVERDUE_AFTER_SECONDS = 120
MAX_JOBS_PER_RUN = 200


def build_call_job_scheduled_payload(job_row: dict | asyncpg.Record) -> dict:
    """
    Same shape as shared/scheduling/call_scheduler.py emits. Pure function.

    scheduled_at must be formatted the same way (isoformat of the DB value),
    otherwise the task queue's task_id would differ and dedupe would not work.
    """
    campaign_id = job_row["campaign_id"]
    return {
        "call_job_id": str(job_row["id"]),
        "customer_id": str(job_row["customer_id"]),
        "scheduled_at": job_row["scheduled_at"].isoformat(),
        "reason": job_row["reason"],
        "campaign_id": str(campaign_id) if campaign_id else None,
    }


class RequeueOverdueJobsJob(ScheduledJob):
    """Restore overdue call jobs whose delayed tasks need to be queued again."""

    name = "requeue_overdue_jobs"
    interval_seconds = 120
    kind = "local_sql"
    description = (
        "pending call jobs overdue > 2 min -> emit call_job.scheduled again (task re-delivery safety net)"
    )

    async def run(self, context: JobContext) -> dict:
        overdue_jobs = await repository.find_overdue_pending_call_jobs(
            context.database, OVERDUE_AFTER_SECONDS, MAX_JOBS_PER_RUN
        )
        if not overdue_jobs:
            return {"requeued": 0}

        with tracer.start_as_current_span("scheduler.requeue_overdue_jobs") as span:
            span.set_attribute("call_jobs.count", len(overdue_jobs))
            # Only events are written (no business change), so one transaction is enough.
            async with context.database.transaction() as connection:
                for job_row in overdue_jobs:
                    event = DomainEvent(
                        event_type=EventType.CALL_JOB_SCHEDULED,
                        source_service=SOURCE_SERVICE_NAME,
                        tenant_id=str(job_row["tenant_id"]),
                        call_id=None,
                        payload=build_call_job_scheduled_payload(job_row),
                    )
                    await save_event_to_outbox(connection, event)

        SCHEDULER_CALL_JOBS_REQUEUED.inc(len(overdue_jobs))
        logger.warning(
            "re-emitted call_job.scheduled for overdue jobs", extra={"requeued": len(overdue_jobs)}
        )
        return {"requeued": len(overdue_jobs), "call_job_ids": [str(row["id"]) for row in overdue_jobs[:20]]}
