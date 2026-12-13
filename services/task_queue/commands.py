"""
Turns call-job events into delayed "dial this job" commands.

This is pure logic (no Redis, no HTTP), so it is easy to unit test.

Which events create a command (see docs/CONTRACTS.md "Who consumes what"):
    call_job.scheduled                    -> deliver at payload.scheduled_at
    call_job.deferred                     -> deliver at payload.next_attempt_at
    call_job.failed with will_retry=true  -> deliver at payload.next_attempt_at
"""

from datetime import datetime, timezone

from shared.events.domain_event import DomainEvent
from shared.events.event_types import EventType
from shared.task_queue.base import QueuedTask

DIAL_CALL_JOB_COMMAND = "dial_call_job"


def parse_time(value: str | None, fallback: datetime) -> datetime:
    """Read an ISO timestamp from an event payload. Missing -> fallback; no timezone -> UTC."""
    if not value:
        return fallback
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def find_delivery_time(event: DomainEvent) -> datetime | None:
    """When should the dispatcher be poked for this event? None = this event needs no task."""
    payload = event.payload

    if event.event_type == EventType.CALL_JOB_SCHEDULED:
        return parse_time(payload.get("scheduled_at"), fallback=event.occurred_at)

    if event.event_type == EventType.CALL_JOB_DEFERRED:
        return parse_time(payload.get("next_attempt_at"), fallback=event.occurred_at)

    if event.event_type == EventType.CALL_JOB_FAILED:
        if payload.get("will_retry") is not True:
            return None  # the job gave up for good -> nothing to deliver
        return parse_time(payload.get("next_attempt_at"), fallback=event.occurred_at)

    return None


def build_dial_task(event: DomainEvent) -> QueuedTask | None:
    """Build the delayed "dial_call_job" task for an event, or None if the event needs no task."""
    call_job_id = event.payload.get("call_job_id")
    if not call_job_id or not event.tenant_id:
        return None

    deliver_at = find_delivery_time(event)
    if deliver_at is None:
        return None

    # Deterministic id: the same job at the same time is always the same task,
    # so a re-delivered event (or the scheduler's safety net) never queues it twice.
    task_id = f"dial:{call_job_id}:{deliver_at.isoformat()}"
    return QueuedTask(
        task_id=task_id,
        command=DIAL_CALL_JOB_COMMAND,
        payload={
            "call_job_id": str(call_job_id),
            "tenant_id": event.tenant_id,
            "correlation_id": event.correlation_id,
            "trace_context": event.trace_context,
        },
        deliver_at=deliver_at,
        attempt=0,
        tenant_id=event.tenant_id,
    )
