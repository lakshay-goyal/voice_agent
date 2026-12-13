"""
Builds the events the call dispatcher emits, and records dial outcomes that
both the dial flow AND the repair jobs need (so the logic exists only once).

Every event gets the job's `tenant_id` (EVENT CONTRACT). Payload shapes are in
docs/CONTRACTS.md (call_job.*, call.failed, alert.raised).
"""

from datetime import datetime, timedelta, timezone

import asyncpg

from shared.config import Settings
from shared.events.domain_event import DomainEvent
from shared.events.event_types import EventType
from shared.events.outbox import save_event_to_outbox
from services.call_dispatcher.metrics import CALL_JOBS_FAILED
from services.call_dispatcher.repository import DispatchRepository

RETRY_DELAY_SECONDS_PER_ATTEMPT = 30  # retry after 30s, 60s, 90s ...


def iso_or_none(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


class DispatchEvents:
    """Small helper that knows how to build the dispatcher's events."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def new_event(
        self, event_type: str, tenant_id, call_id, correlation_id: str, payload: dict
    ) -> DomainEvent:
        return DomainEvent(
            event_type=event_type,
            source_service=self.settings.service_name,
            tenant_id=str(tenant_id),
            call_id=str(call_id) if call_id else None,
            correlation_id=correlation_id,
            payload=payload,
        )


class DialFailureRecorder:
    """
    Records "this dial attempt did not work" - used by the dial flow (provider
    error) and by reconcile-dials (provider never heard of the call).

    attempt < max_call_attempts -> job back to 'pending' + call_job.failed (will_retry)
                                   -> the task queue re-enqueues it at next_attempt_at
    otherwise                   -> job + call 'failed' + call_job.failed + call.failed
    """

    def __init__(self, settings: Settings, repository: DispatchRepository, events: DispatchEvents):
        self.settings = settings
        self.repository = repository
        self.events = events

    async def record(
        self,
        connection: asyncpg.Connection,
        job: dict,
        call_id: str | None,
        dial_idempotency_key: str | None,
        attempt: int,
        error_message: str,
        retry_delay_seconds: float | None = None,
    ) -> bool:
        """Returns True if the job will be retried. MUST run inside a transaction."""
        tenant_id = job["tenant_id"]
        will_retry = attempt < self.settings.max_call_attempts
        correlation_id = call_id or str(job["id"])
        next_attempt_at = None

        if will_retry:
            if retry_delay_seconds is None:
                retry_delay_seconds = RETRY_DELAY_SECONDS_PER_ATTEMPT * attempt
            next_attempt_at = datetime.now(timezone.utc) + timedelta(seconds=retry_delay_seconds)
            await self.repository.reschedule_after_failure(
                connection, tenant_id, job["id"], dial_idempotency_key, error_message, next_attempt_at
            )
        else:
            await self.repository.mark_job_failed(
                connection, tenant_id, job["id"], call_id, dial_idempotency_key, error_message
            )

        job_failed_event = self.events.new_event(
            EventType.CALL_JOB_FAILED,
            tenant_id,
            call_id,
            correlation_id,
            {
                "call_job_id": str(job["id"]),
                "error": error_message,
                "attempt": attempt,
                "will_retry": will_retry,
                "next_attempt_at": iso_or_none(next_attempt_at),
            },
        )
        await save_event_to_outbox(connection, job_failed_event)

        # Only when we give up is the CALL itself failed.
        if not will_retry and call_id is not None:
            call_failed_event = self.events.new_event(
                EventType.CALL_FAILED,
                tenant_id,
                call_id,
                correlation_id,
                {"reason": error_message, "call_job_id": str(job["id"]), "provider_call_id": None},
            )
            await save_event_to_outbox(connection, call_failed_event)

        CALL_JOBS_FAILED.labels(will_retry=str(will_retry).lower()).inc()
        return will_retry
