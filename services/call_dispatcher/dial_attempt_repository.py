"""Persist each dial attempt and its related job and call changes on one connection.

The caller owns the transaction so these changes commit with the outcome event."""

from datetime import datetime

from uuid import UUID

import asyncpg


async def start_dialing(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    job: dict,
    attempt: int,
    dial_idempotency_key: str,
    customer_phone: str,
    tenant_phone_number: str | None,
    agent_config_id: str | UUID | None,
) -> str:
    """
    Save "we are about to dial" BEFORE calling the provider. Returns our calls.id.

    - creates the `calls` row (or reuses the never-dialed row of an earlier
      failed attempt), so webhooks can always find our call
    - job -> 'dialing' with its idempotency key
    - one `dial_attempts` row (counts towards the daily quota)
    """
    call_id = None
    if job["call_id"] is not None:
        call_id = await connection.fetchval(
            """
            UPDATE calls
            SET agent_config_id = $3, tenant_phone_number = $4, updated_at = now()
            WHERE id = $1 AND tenant_id = $2 AND status = 'queued' AND provider_call_id IS NULL
            RETURNING id
            """,
            job["call_id"],
            tenant_id,
            agent_config_id,
            tenant_phone_number,
        )

    if call_id is None:
        call_id = await connection.fetchval(
            """
            INSERT INTO calls (tenant_id, direction, status, call_job_id, customer_id, agent_config_id,
                               customer_phone, tenant_phone_number)
            VALUES ($1, 'outbound', 'queued', $2, $3, $4, $5, $6)
            RETURNING id
            """,
            tenant_id,
            job["id"],
            job["customer_id"],
            agent_config_id,
            customer_phone,
            tenant_phone_number,
        )

    await connection.execute(
        """
        UPDATE call_jobs
        SET status = 'dialing', attempts = $3, dial_idempotency_key = $4,
            dialing_started_at = now(), call_id = $5, updated_at = now()
        WHERE id = $1 AND tenant_id = $2
        """,
        job["id"],
        tenant_id,
        attempt,
        dial_idempotency_key,
        call_id,
    )
    await connection.execute(
        """
        INSERT INTO dial_attempts (tenant_id, call_job_id, call_id, attempt, dial_idempotency_key)
        VALUES ($1, $2, $3, $4, $5)
        """,
        tenant_id,
        job["id"],
        call_id,
        attempt,
        dial_idempotency_key,
    )
    return str(call_id)


async def mark_dialed(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    job_id: str | UUID,
    call_id: str | UUID | None,
    dial_idempotency_key: str,
    provider_call_id: str,
) -> bool:
    """
    The provider accepted the dial: remember its call id. Returns False if the
    job was no longer 'dialing' (someone else - e.g. reconcile-dials - already settled it).
    """
    updated_job_id = await connection.fetchval(
        """
        UPDATE call_jobs SET status = 'dialed', last_error = NULL, updated_at = now()
        WHERE id = $1 AND tenant_id = $2 AND status = 'dialing' AND dial_idempotency_key = $3
        RETURNING id
        """,
        job_id,
        tenant_id,
        dial_idempotency_key,
    )
    if updated_job_id is None:
        return False

    # Webhooks can arrive before this runs (status already 'in_progress'),
    # so we only move 'queued' -> 'ringing' and never go backwards.
    # COALESCE: the API may already have stored the provider id from a webhook.
    await connection.execute(
        """
        UPDATE calls
        SET provider_call_id = COALESCE(provider_call_id, $3),
            status = CASE WHEN status = 'queued' THEN 'ringing' ELSE status END,
            updated_at = now()
        WHERE id = $1 AND tenant_id = $2
        """,
        call_id,
        tenant_id,
        provider_call_id,
    )
    await finish_dial_attempt(tenant_id, connection, dial_idempotency_key, "dialed", provider_call_id, None)
    return True


async def reschedule_after_failure(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    job_id: str | UUID,
    dial_idempotency_key: str,
    error: str,
    next_attempt_at: datetime,
) -> None:
    """The dial failed but we will try again: back to 'pending' at `next_attempt_at`."""
    await connection.execute(
        """
        UPDATE call_jobs
        SET status = 'pending', scheduled_at = $3, last_error = $4, updated_at = now()
        WHERE id = $1 AND tenant_id = $2
        """,
        job_id,
        tenant_id,
        next_attempt_at,
        error,
    )
    if dial_idempotency_key:
        await finish_dial_attempt(tenant_id, connection, dial_idempotency_key, "failed", None, error)


async def mark_job_failed(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    job_id: str | UUID,
    call_id: str | UUID | None,
    dial_idempotency_key: str | None,
    error: str,
) -> None:
    """We gave up: the job and its call (if any) are both 'failed'."""
    await connection.execute(
        """
        UPDATE call_jobs SET status = 'failed', last_error = $3, updated_at = now()
        WHERE id = $1 AND tenant_id = $2
        """,
        job_id,
        tenant_id,
        error,
    )
    if call_id is not None:
        await connection.execute(
            """
            UPDATE calls SET status = 'failed', ended_reason = 'error', updated_at = now()
            WHERE id = $1 AND tenant_id = $2 AND status IN ('queued', 'ringing')
            """,
            call_id,
            tenant_id,
        )
    if dial_idempotency_key:
        await finish_dial_attempt(tenant_id, connection, dial_idempotency_key, "failed", None, error)


async def finish_dial_attempt(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    dial_idempotency_key: str,
    status: str,
    provider_call_id: str | None,
    error: str | None,
) -> None:
    await connection.execute(
        """
        UPDATE dial_attempts
        SET status = $3, provider_call_id = COALESCE($4, provider_call_id), error_message = $5, finished_at = now()
        WHERE dial_idempotency_key = $2 AND tenant_id = $1
        """,
        tenant_id,
        dial_idempotency_key,
        status,
        provider_call_id,
        error,
    )
