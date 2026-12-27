"""SQL for claiming call jobs, refusing dispatch, and locking, counting and settling abandoned claims."""

from datetime import datetime

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def claim_job(tenant_id: str, database: Database, job_id: str, slack_seconds: float) -> dict | None:
    """
    Move ONE job from 'pending' to 'claimed'. Returns the job, or None if it is not claimable.

    A single UPDATE ... WHERE status = 'pending' is atomic: if the same task
    is delivered twice at the same moment, only one UPDATE finds the row
    still 'pending'. The other one gets None -> HTTP 409, nothing dialed twice.
    `slack_seconds` tolerates small clock differences between machines.
    """
    row = await database.fetchrow(
        """
        UPDATE call_jobs
        SET status = 'claimed', claimed_at = now(), updated_at = now()
        WHERE id = $1
          AND tenant_id = $2
          AND status = 'pending'
          AND scheduled_at <= now() + make_interval(secs => $3)
        RETURNING *
        """,
        job_id,
        tenant_id,
        float(slack_seconds),
    )
    return dict(row) if row is not None else None


async def block_job(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    job_id: str | UUID,
    reason: str,
) -> None:
    await connection.execute(
        """
        UPDATE call_jobs SET status = 'blocked', last_error = $3, updated_at = now()
        WHERE id = $1 AND tenant_id = $2
        """,
        job_id,
        tenant_id,
        reason,
    )


async def defer_job(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    job_id: str | UUID,
    reason: str,
    next_attempt_at: datetime,
) -> None:
    """Back to 'pending', due again at `next_attempt_at` (deferring does NOT use up an attempt)."""
    await connection.execute(
        """
        UPDATE call_jobs
        SET status = 'pending', scheduled_at = $3, last_error = $4, updated_at = now()
        WHERE id = $1 AND tenant_id = $2
        """,
        job_id,
        tenant_id,
        next_attempt_at,
        f"deferred: {reason}",
    )


async def find_stale_dialing_jobs(database: Database, older_than_seconds: int, limit: int) -> list[dict]:
    """Jobs stuck in 'dialing': we do not know whether the provider placed the call."""
    rows = await database.fetch(
        """
        SELECT id, tenant_id, call_id, attempts, dial_idempotency_key
        FROM call_jobs
        WHERE status = 'dialing'
          AND dialing_started_at < now() - make_interval(secs => $1)
        ORDER BY dialing_started_at
        LIMIT $2
        """,
        float(older_than_seconds),
        limit,
    )
    return [dict(row) for row in rows]


async def lock_job_if_dialing(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    job_id: str | UUID,
    dial_idempotency_key: str,
) -> dict | None:
    """Re-check (and lock) a job inside the repair transaction - it may have been settled meanwhile."""
    row = await connection.fetchrow(
        """
        SELECT * FROM call_jobs
        WHERE id = $1 AND tenant_id = $2 AND status = 'dialing' AND dial_idempotency_key = $3
        FOR UPDATE
        """,
        job_id,
        tenant_id,
        dial_idempotency_key,
    )
    return dict(row) if row is not None else None


async def lock_stuck_claimed_jobs(
    connection: asyncpg.Connection,
    stuck_minutes: int,
    limit: int,
) -> list[dict]:
    """Lock a bounded cross-tenant recovery batch; every subsequent write is tenant-scoped."""
    rows = await connection.fetch(
        """
        SELECT id, tenant_id, call_id, attempts, recovery_resets
        FROM call_jobs
        WHERE status = 'claimed'
          AND claimed_at < now() - make_interval(mins => $1)
        ORDER BY claimed_at
        LIMIT $2
        FOR UPDATE SKIP LOCKED
        """,
        stuck_minutes,
        limit,
    )
    return [dict(row) for row in rows]


async def reset_claimed_job(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    job_id: str | UUID,
) -> dict | None:
    """Count a recovery reset only while the tenant's job is still claimed."""
    row = await connection.fetchrow(
        """
        UPDATE call_jobs
        SET status = 'pending', scheduled_at = now(), recovery_resets = recovery_resets + 1,
            last_error = 'reset by recovery: stuck in claimed', updated_at = now()
        WHERE id = $1 AND tenant_id = $2 AND status = 'claimed'
        RETURNING id, tenant_id, attempts, scheduled_at, recovery_resets
        """,
        job_id,
        tenant_id,
    )
    return dict(row) if row is not None else None


async def fail_dialed_job(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    job_id: str | UUID,
    call_id: str | UUID,
    error: str,
) -> bool:
    """
    Finish the 'dialed' job of a call that failed. Returns False if there was nothing to finish.

    `call_id` must still be the job's current call: an older call of the same job may time
    out while the job is already waiting for, or running, a newer dial.
    """
    finished_job_id = await connection.fetchval(
        """
        UPDATE call_jobs SET status = 'failed', last_error = $4, updated_at = now()
        WHERE id = $1 AND tenant_id = $2 AND call_id = $3 AND status = 'dialed'
        RETURNING id
        """,
        job_id,
        tenant_id,
        call_id,
        error,
    )
    return finished_job_id is not None


async def fail_undialed_call(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    call_id: str | UUID,
) -> bool:
    """Report whether an undialed call changed, so live/final calls emit no failure."""
    row = await connection.fetchrow(
        """
        UPDATE calls SET status = 'failed', ended_reason = 'error', updated_at = now()
        WHERE id = $1 AND tenant_id = $2 AND status IN ('queued', 'ringing')
        RETURNING id
        """,
        call_id,
        tenant_id,
    )
    return row is not None
