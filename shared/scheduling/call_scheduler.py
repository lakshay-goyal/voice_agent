"""
The APPLICATION SCHEDULING INTERFACE.

The architecture says: "Event Processing turns commerce events into call jobs
via the application scheduling interface". This module IS that interface.
Everybody who wants an outbound call goes through `schedule_call_job()`:

    - the admin API         (POST /api/call-jobs)
    - the schedule_callback tool (during a live call)
    - the workflow engine   (commerce events, campaigns)

It inserts the `call_jobs` row and the `call_job.scheduled` event in the
SAME transaction (transactional outbox). The task queue service listens to
`call_job.scheduled` and delivers a "dial job X" command to the call
dispatcher at `scheduled_at` (this is our local "Cloud Tasks").

Idempotency: callers can pass `idempotency_key` (e.g. "commerce:<event_id>").
The same key never creates two jobs - the existing job is returned instead.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import asyncpg

from shared.events.domain_event import DomainEvent
from shared.events.event_types import EventType
from shared.events.outbox import save_event_to_outbox


@dataclass
class CallJobRequest:
    """Everything needed to schedule one outbound call."""

    tenant_id: str
    customer_id: UUID
    reason: str
    source_service: str
    agent_config_id: UUID | None = None
    scheduled_at: datetime | None = None          # None = as soon as possible
    campaign_id: UUID | None = None
    idempotency_key: str | None = None            # same key -> same job, never two
    correlation_id: str | None = None
    causation_id: str | None = None
    # No-answer redials (migration 013): the ROOT job of the chain and how many redials came before.
    redial_of_job_id: UUID | None = None
    redial_number: int = 0


async def schedule_call_job(connection: asyncpg.Connection, request: CallJobRequest) -> asyncpg.Record:
    """
    Insert a call job and its event. MUST be called inside `database.transaction()`.

    Returns the call_jobs row (the existing one if the idempotency key was used before).
    """
    job = await connection.fetchrow(
        """
        INSERT INTO call_jobs (tenant_id, customer_id, agent_config_id, reason, scheduled_at,
                               campaign_id, idempotency_key, redial_of_job_id, redial_number)
        VALUES ($1, $2, $3, $4, COALESCE($5, now()), $6, $7, $8, $9)
        ON CONFLICT (tenant_id, idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING
        RETURNING *
        """,
        UUID(str(request.tenant_id)),
        request.customer_id,
        request.agent_config_id,
        request.reason,
        request.scheduled_at,
        request.campaign_id,
        request.idempotency_key,
        request.redial_of_job_id,
        request.redial_number,
    )

    if job is None:
        # The idempotency key was used before -> return that job, emit nothing new.
        return await connection.fetchrow(
            "SELECT * FROM call_jobs WHERE tenant_id = $1 AND idempotency_key = $2",
            UUID(str(request.tenant_id)),
            request.idempotency_key,
        )

    event = DomainEvent(
        event_type=EventType.CALL_JOB_SCHEDULED,
        source_service=request.source_service,
        tenant_id=str(request.tenant_id),
        call_id=None,  # no call exists yet
        causation_id=request.causation_id,
        payload={
            "call_job_id": str(job["id"]),
            "customer_id": str(request.customer_id),
            "scheduled_at": job["scheduled_at"].isoformat(),
            "reason": request.reason,
            "campaign_id": str(request.campaign_id) if request.campaign_id else None,
        },
    )
    if request.correlation_id:
        event.correlation_id = request.correlation_id

    await save_event_to_outbox(connection, event)
    return job
