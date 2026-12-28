"""Tenant-scoped post-call queries.

Prepare uses read_finished_call, read_crm_target and list/existence functions on
the database pool without locks. Handlers lock the call and write conclusions,
CRM progress and artifact references on the consumer transaction connection.
"""

import asyncpg


_FINISHED_CALL_SELECT = """

        SELECT calls.id, calls.tenant_id, calls.customer_id, calls.agent_config_id, calls.call_job_id,
               calls.direction, calls.status, calls.customer_phone, calls.duration_seconds, calls.ended_at,
               COALESCE(calls.ended_reason, call_reports.ended_reason)   AS ended_reason,
               COALESCE(calls.summary, call_reports.summary)             AS summary,
               COALESCE(calls.transcript, call_reports.transcript)       AS transcript,
               COALESCE(calls.recording_url, call_reports.recording_url) AS recording_url,
               calls.post_processed_at,
               customers.full_name      AS customer_name,
               customers.email          AS customer_email,
               customers.phone_number   AS customer_phone_number,
               customers.do_not_call    AS customer_do_not_call,
               customers.consent_status AS customer_consent_status,
               call_jobs.reason         AS call_job_reason,
               call_jobs.redial_number  AS call_job_redial_number
        FROM calls
        LEFT JOIN customers    ON customers.id = calls.customer_id AND customers.tenant_id = calls.tenant_id
        LEFT JOIN call_reports ON call_reports.call_id = calls.id AND call_reports.tenant_id = calls.tenant_id
        LEFT JOIN call_jobs    ON call_jobs.id = calls.call_job_id AND call_jobs.tenant_id = calls.tenant_id
        WHERE calls.tenant_id = $1 AND calls.id = $2
"""


async def read_finished_call(connection_or_database, tenant_id: str, call_id: str) -> asyncpg.Record | None:
    """Read facts without a row lock so prepare can perform I/O safely."""
    return await connection_or_database.fetchrow(_FINISHED_CALL_SELECT, tenant_id, call_id)


async def lock_finished_call(
    connection: asyncpg.Connection, tenant_id: str, call_id: str
) -> asyncpg.Record | None:
    """Serialize conclusions for a call and recheck its done marker under the lock."""
    return await connection.fetchrow(_FINISHED_CALL_SELECT + " FOR UPDATE OF calls", tenant_id, call_id)


async def call_has_messages(connection_or_database, tenant_id: str, call_id: str) -> bool:
    """Include messages-only conversations in the archive fan-out."""
    return await connection_or_database.fetchval(
        "SELECT EXISTS (SELECT 1 FROM call_messages WHERE tenant_id = $1 AND call_id = $2)",
        tenant_id,
        call_id,
    )


async def read_crm_target(connection_or_database, tenant_id: str, call_id: str) -> asyncpg.Record | None:
    """Resolve trusted current contact and sync state before any CRM I/O."""
    return await connection_or_database.fetchrow(
        """SELECT calls.id, calls.customer_id,
                  COALESCE(calls.customer_phone, customers.phone_number) AS customer_phone,
                  calls.crm_synced_at
           FROM calls LEFT JOIN customers ON customers.id = calls.customer_id
                                         AND customers.tenant_id = calls.tenant_id
           WHERE calls.tenant_id = $1 AND calls.id = $2""",
        tenant_id,
        call_id,
    )


async def mark_crm_synced(connection: asyncpg.Connection, tenant_id: str, call_id: str) -> bool:
    """Set the CRM done marker once, preserving its original timestamp on replay."""
    return (
        await connection.fetchval(
            """UPDATE calls SET crm_synced_at = now(), updated_at = now()
           WHERE tenant_id = $1 AND id = $2 AND crm_synced_at IS NULL RETURNING id""",
            tenant_id,
            call_id,
        )
        is not None
    )


async def list_call_messages(
    connection: asyncpg.Connection, tenant_id: str, call_id: str
) -> list[asyncpg.Record]:
    """The conversation lines of the call, in the order they were spoken."""
    return await connection.fetch(
        """
        SELECT position, role, content, spoken_at
        FROM call_messages
        WHERE tenant_id = $1 AND call_id = $2
        ORDER BY position
        """,
        tenant_id,
        call_id,
    )


async def list_tool_uses(
    connection: asyncpg.Connection, tenant_id: str, call_id: str
) -> list[asyncpg.Record]:
    """Every tool the agent used during the call (name + status), oldest first."""
    return await connection.fetch(
        """
        SELECT tool_name, status
        FROM tool_invocations
        WHERE tenant_id = $1 AND call_id = $2
        ORDER BY started_at
        """,
        tenant_id,
        call_id,
    )


async def get_handoff_contact(
    connection: asyncpg.Connection, tenant_id: str, call_id: str, customer_id
) -> asyncpg.Record | None:
    """
    Who is being handed to a human RIGHT NOW (call.transfer_requested): name and phone.

    No lock: the call is still live and the API keeps updating its row. The customer is
    the call's own, or the one the agent identified during the call (`customer_id` from
    the event, may be None) - always looked up inside the same tenant.
    """
    return await connection.fetchrow(
        """
        SELECT calls.customer_phone,
               customers.full_name    AS customer_name,
               customers.phone_number AS customer_phone_number
        FROM calls
        LEFT JOIN customers ON customers.tenant_id = calls.tenant_id
                           AND customers.id = COALESCE(calls.customer_id, $3::uuid)
        WHERE calls.tenant_id = $1 AND calls.id = $2
        """,
        tenant_id,
        call_id,
        customer_id,
    )


async def get_tenant_alert_email(connection: asyncpg.Connection, tenant_id: str) -> str | None:
    """Where this tenant wants its operational alerts (None = use the platform support e-mail)."""
    return await connection.fetchval("SELECT alert_email FROM tenants WHERE id = $1", tenant_id)


async def save_post_call_conclusions(
    connection: asyncpg.Connection,
    tenant_id: str,
    call_id: str,
    intent: str,
    resolution_status: str,
    summary: str,
) -> None:
    """
    Save intent + resolution status + post_processed_at on the call.

    The summary is only written when the call has none yet: a provider summary
    is never overwritten, a generated one fills the gap ("register or generate").
    """
    await connection.execute(
        """
        UPDATE calls
        SET intent = $3,
            resolution_status = $4,
            summary = COALESCE(NULLIF(summary, ''), $5),
            post_processed_at = now(),
            updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        call_id,
        intent,
        resolution_status,
        summary,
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


async def call_artifact_exists(
    connection: asyncpg.Connection, tenant_id: str, call_id: str, kind: str
) -> bool:
    """True when this call already has an artifact of this kind (lets a replay skip a re-download)."""
    found_id = await connection.fetchval(
        "SELECT id FROM call_artifacts WHERE tenant_id = $1 AND call_id = $2 AND kind = $3",
        tenant_id,
        call_id,
        kind,
    )
    return found_id is not None


async def lock_late_report(
    connection: asyncpg.Connection, tenant_id: str, call_id: str, call_report_id
) -> asyncpg.Record | None:
    """Lock only the call, requiring its report and tenant to match the event."""
    return await connection.fetchrow(
        """SELECT calls.post_processed_at, calls.summary AS call_summary,
                  COALESCE(calls.transcript, call_reports.transcript) AS transcript,
                  COALESCE(calls.recording_url, call_reports.recording_url) AS recording_url,
                  call_reports.summary AS report_summary,
                  calls.customer_id, calls.status, calls.ended_at,
                  COALESCE(calls.ended_reason, call_reports.ended_reason) AS ended_reason
           FROM calls
           JOIN call_reports ON call_reports.tenant_id = calls.tenant_id AND call_reports.call_id = calls.id
           WHERE calls.tenant_id = $1 AND calls.id = $2 AND call_reports.id = $3
           FOR UPDATE OF calls""",
        tenant_id,
        call_id,
        call_report_id,
    )


async def replace_call_summary(
    connection: asyncpg.Connection, tenant_id: str, call_id: str, summary: str
) -> bool:
    """Register a distinct provider summary only after analysis has finished."""
    return (
        await connection.fetchval(
            """UPDATE calls SET summary = $3, updated_at = now()
               WHERE tenant_id = $1 AND id = $2 AND post_processed_at IS NOT NULL
                 AND summary IS DISTINCT FROM $3 RETURNING id""",
            tenant_id,
            call_id,
            summary,
        )
        is not None
    )
