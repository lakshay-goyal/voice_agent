"""SQL for claiming call jobs, refusing dispatch, and recovering abandoned claims."""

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


async def reset_stuck_claimed_jobs(
    connection: asyncpg.Connection,
    stuck_minutes: int,
    limit: int,
) -> list[dict]:
    """'claimed' for too long = the dispatcher crashed before dialing -> back to 'pending' (due now)."""
    rows = await connection.fetch(
        """
        UPDATE call_jobs
        SET status = 'pending', scheduled_at = now(),
            last_error = 'reset by recovery: stuck in claimed', updated_at = now()
        WHERE id IN (
            SELECT id FROM call_jobs
            WHERE status = 'claimed'
              AND claimed_at < now() - make_interval(mins => $1)
            LIMIT $2
            FOR UPDATE SKIP LOCKED
        )
        RETURNING id, tenant_id, attempts, scheduled_at
        """,
        stuck_minutes,
        limit,
    )
    return [dict(row) for row in rows]
