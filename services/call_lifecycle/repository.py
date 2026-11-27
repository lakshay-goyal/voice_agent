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

FINISHED_CALL_STATUSES = ("finalized", "failed")


async def get_call(connection: asyncpg.Connection, tenant_id: str, call_id: str) -> asyncpg.Record | None:
    """Read one call (without locking)."""
    return await connection.fetchrow(
        "SELECT * FROM calls WHERE tenant_id = $1 AND id = $2", tenant_id, call_id
    )


async def lock_call_with_customer(connection: asyncpg.Connection, tenant_id: str, call_id: str) -> asyncpg.Record | None:
    """
    Read the call row together with its customer and LOCK the call row.

    WHY lock: two workers could finalize the same call at once (e.g. call.ended
    and call.failed). FOR UPDATE makes the second one wait and then see the
    already-finalized status.
    """
    return await connection.fetchrow(
        """
        SELECT calls.*,
               customers.full_name    AS customer_name,
               customers.email        AS customer_email,
               customers.phone_number AS customer_phone_number
        FROM calls
        LEFT JOIN customers ON customers.id = calls.customer_id AND customers.tenant_id = calls.tenant_id
        WHERE calls.tenant_id = $1 AND calls.id = $2
        FOR UPDATE OF calls
        """,
        tenant_id,
        call_id,
    )


async def get_customer(connection: asyncpg.Connection, tenant_id: str, customer_id: str) -> asyncpg.Record | None:
    return await connection.fetchrow(
        "SELECT id, full_name, phone_number, email FROM customers WHERE tenant_id = $1 AND id = $2",
        tenant_id,
        customer_id,
    )


async def get_tenant_alert_email(connection: asyncpg.Connection, tenant_id: str) -> str | None:
    """Where this tenant wants its operational alerts (None = use the platform support e-mail)."""
    return await connection.fetchval("SELECT alert_email FROM tenants WHERE id = $1", tenant_id)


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
          AND status NOT IN ('forwarding', 'ended', 'finalized', 'failed')
        """,
        tenant_id,
        call_id,
        started_at,
    )


async def mark_call_forwarding(connection: asyncpg.Connection, tenant_id: str, call_id: str) -> None:
    """The caller is being handed to a human. Never moves a finished call backwards."""
    await connection.execute(
        """
        UPDATE calls
        SET status = 'forwarding',
            updated_at = now()
        WHERE tenant_id = $1 AND id = $2
          AND status NOT IN ('ended', 'finalized', 'failed')
        """,
        tenant_id,
        call_id,
    )


async def save_end_of_call_report(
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
    await connection.execute(
        """
        UPDATE calls
        SET status = 'ended',
            started_at = COALESCE(started_at, $3),
            ended_at = $4,
            duration_seconds = $5,
            ended_reason = $6,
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


async def insert_call_artifact(
    connection: asyncpg.Connection,
    tenant_id: str,
    call_id: str,
    kind: str,
    storage_key: str,
    content_type: str,
    size_bytes: int,
) -> str | None:
    """
    Remember where an artifact of this call is stored (the bytes are in Cloud Storage).

    Returns the new row id, or None when this call already has an artifact of
    this kind (UNIQUE (call_id, kind)) - then no second `artifact.stored` is emitted.
    """
    artifact_id = await connection.fetchval(
        """
        INSERT INTO call_artifacts (tenant_id, call_id, kind, storage_key, content_type, size_bytes)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (call_id, kind) DO NOTHING
        RETURNING id
        """,
        tenant_id,
        call_id,
        kind,
        storage_key,
        content_type,
        size_bytes,
    )
    return str(artifact_id) if artifact_id else None


async def call_artifact_exists(connection: asyncpg.Connection, tenant_id: str, call_id: str, kind: str) -> bool:
    """True when this call already has an artifact of this kind (lets a replay skip a re-download)."""
    found_id = await connection.fetchval(
        "SELECT id FROM call_artifacts WHERE tenant_id = $1 AND call_id = $2 AND kind = $3",
        tenant_id,
        call_id,
        kind,
    )
    return found_id is not None
