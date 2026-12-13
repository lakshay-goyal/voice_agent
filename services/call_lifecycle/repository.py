"""
All SQL used by the call lifecycle worker.

Every function takes the `connection` from handle_event, so all writes
happen inside the consumer's idempotent transaction.

Multi-tenancy: every query filters by (or writes) `tenant_id`. The tenant
comes from the event envelope, which the API filled from TRUSTED data
(our own calls row / the tenant's phone number).
"""

from datetime import datetime

import asyncpg


async def get_call(connection: asyncpg.Connection, tenant_id: str, call_id: str) -> asyncpg.Record | None:
    """Read one call (without locking)."""
    return await connection.fetchrow(
        "SELECT * FROM calls WHERE tenant_id = $1 AND id = $2", tenant_id, call_id
    )


async def lock_call(connection: asyncpg.Connection, tenant_id: str, call_id: str) -> asyncpg.Record | None:
    """
    Read one call and LOCK its row until the transaction ends.

    WHY lock: two workers could change the same call at once (e.g. call.report.received
    and call.failed, or call.ended and a late call.started). FOR UPDATE makes the second
    one wait and then see the status the first one wrote, so "check the status order,
    then update" is safe.
    """
    return await connection.fetchrow(
        "SELECT * FROM calls WHERE tenant_id = $1 AND id = $2 FOR UPDATE",
        tenant_id,
        call_id,
    )


# ----------------------------------------------------------------------
# Live status changes. The caller has locked the row with lock_call() and
# checked call_status.can_move_to() first, so these UPDATEs stay simple:
# the "never move backwards" rule lives in ONE place (call_status.py).
# ----------------------------------------------------------------------


async def mark_call_in_progress(
    connection: asyncpg.Connection, tenant_id: str, call_id: str, started_at: datetime | None
) -> None:
    """Set status in_progress; keep an existing started_at (first value wins)."""
    await connection.execute(
        """
        UPDATE calls
        SET status = 'in_progress',
            started_at = COALESCE(started_at, $3, now()),
            updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        call_id,
        started_at,
    )


async def mark_call_forwarding(connection: asyncpg.Connection, tenant_id: str, call_id: str) -> None:
    """The caller is being handed to a human."""
    await connection.execute(
        """
        UPDATE calls
        SET status = 'forwarding',
            updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        call_id,
    )


async def mark_call_ended(
    connection: asyncpg.Connection,
    tenant_id: str,
    call_id: str,
    ended_at: datetime | None,
    ended_reason: str | None,
) -> None:
    """The customer hung up. Values already on the row (e.g. from the report) are kept."""
    await connection.execute(
        """
        UPDATE calls
        SET status = 'ended',
            ended_at = COALESCE(ended_at, $3, now()),
            ended_reason = COALESCE(ended_reason, $4),
            updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        call_id,
        ended_at,
        ended_reason,
    )


async def save_call_report(
    connection: asyncpg.Connection,
    tenant_id: str,
    call_id: str,
    started_at: datetime | None,
    ended_at: datetime | None,
    duration_seconds: int | None,
    ended_reason: str | None,
    summary: str | None,
    transcript: str | None,
    recording_url: str | None,
) -> None:
    """
    Copy the end-of-call report onto the call row (the dashboard reads it there).
    The status is not touched here: the finalizer sets the final status right after.
    The hang-up's ended_at / ended_reason are kept when the report has none.
    """
    await connection.execute(
        """
        UPDATE calls
        SET started_at = COALESCE(started_at, $3),
            ended_at = COALESCE($4, ended_at),
            duration_seconds = $5,
            ended_reason = COALESCE($6, ended_reason),
            summary = $7,
            transcript = $8,
            recording_url = $9,
            updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        call_id,
        started_at,
        ended_at,
        duration_seconds,
        ended_reason,
        summary,
        transcript,
        recording_url,
    )


async def save_call_message(
    connection: asyncpg.Connection,
    tenant_id: str,
    call_id: str,
    position: int,
    role: str,
    content: str,
    spoken_at: datetime | None,
) -> None:
    """Insert one conversation line. A replayed event does not create duplicates."""
    await connection.execute(
        """
        INSERT INTO call_messages (tenant_id, call_id, position, role, content, spoken_at)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (call_id, position) DO NOTHING
        """,
        tenant_id,
        call_id,
        position,
        role,
        content,
        spoken_at,
    )


async def count_tool_invocations(connection: asyncpg.Connection, tenant_id: str, call_id: str) -> int:
    return await connection.fetchval(
        "SELECT count(*) FROM tool_invocations WHERE tenant_id = $1 AND call_id = $2", tenant_id, call_id
    )


async def set_final_call_status(
    connection: asyncpg.Connection, tenant_id: str, call_id: str, status: str, ended_reason: str | None = None
) -> None:
    """Set 'finalized' or 'failed'. ended_reason is only overwritten when given."""
    await connection.execute(
        """
        UPDATE calls
        SET status = $3,
            ended_reason = COALESCE($4, ended_reason),
            ended_at = COALESCE(ended_at, now()),
            updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        call_id,
        status,
        ended_reason,
    )


async def mark_call_job_completed(connection: asyncpg.Connection, tenant_id: str, call_job_id) -> None:
    await connection.execute(
        "UPDATE call_jobs SET status = 'completed', updated_at = now() WHERE tenant_id = $1 AND id = $2",
        tenant_id,
        call_job_id,
    )


async def has_call_report(connection: asyncpg.Connection, tenant_id: str, call_id: str) -> bool:
    """A saved report wins over a timeout even before its event reaches lifecycle."""
    return await connection.fetchval(
        "SELECT EXISTS (SELECT 1 FROM call_reports WHERE tenant_id = $1 AND call_id = $2)",
        tenant_id,
        call_id,
    )


async def set_duration_if_missing(
    connection: asyncpg.Connection, tenant_id: str, call_id: str, duration_seconds: int
) -> None:
    """Preserve an existing duration when deriving the missing report's value."""
    await connection.execute(
        """UPDATE calls SET duration_seconds = COALESCE(duration_seconds, $3), updated_at = now()
           WHERE tenant_id = $1 AND id = $2""",
        tenant_id,
        call_id,
        duration_seconds,
    )


async def enrich_call_from_late_report(
    connection: asyncpg.Connection,
    tenant_id: str,
    call_id: str,
    started_at: datetime | None,
    ended_at: datetime | None,
    ended_reason: str | None,
    summary: str | None,
    transcript: str | None,
    recording_url: str | None,
) -> None:
    """Fill empty material only; status and the billed duration are immutable here."""
    await connection.execute(
        """UPDATE calls
           SET started_at = COALESCE(started_at, $3),
               ended_at = COALESCE(ended_at, $4),
               ended_reason = COALESCE(NULLIF(ended_reason, ''), $5),
               summary = COALESCE(NULLIF(summary, ''), $6),
               transcript = COALESCE(NULLIF(transcript, ''), $7),
               recording_url = COALESCE(NULLIF(recording_url, ''), $8),
               updated_at = now()
           WHERE tenant_id = $1 AND id = $2""",
        tenant_id,
        call_id,
        started_at,
        ended_at,
        ended_reason,
        summary,
        transcript,
        recording_url,
    )
