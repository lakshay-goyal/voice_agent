"""Shared SQL eligibility for silent-call failures and missing-report reconciliation."""

from uuid import UUID
import asyncpg

# These fixed fragments are reused by reads and locked writes to prevent drift.
#
# The locked writes use `id = ANY(ARRAY(SELECT ... LIMIT n FOR UPDATE SKIP LOCKED))`, not
# `id IN (SELECT ...)`: with some query plans Postgres runs an IN subquery again for every
# row, skips the rows it just updated, and so updates more than n rows.
SILENT_CALL_RULE = """
            FROM calls
            LEFT JOIN call_jobs ON call_jobs.id = calls.call_job_id AND call_jobs.tenant_id = calls.tenant_id
            LEFT JOIN inbox_events started_marker
                   ON started_marker.tenant_id = calls.tenant_id
                  AND started_marker.provider = 'vapi'
                  AND started_marker.provider_event_key = 'call-event:' || calls.id::text || ':call.started'
            LEFT JOIN inbox_events ended_marker
                   ON ended_marker.tenant_id = calls.tenant_id
                  AND ended_marker.provider = 'vapi'
                  AND ended_marker.provider_event_key = 'call-event:' || calls.id::text || ':call.ended'
            WHERE (
                    -- never answered: no call.started and no call.ended was sent
                    (calls.status IN ('queued', 'ringing')
                     AND started_marker.id IS NULL AND ended_marker.id IS NULL
                     AND calls.updated_at < now() - make_interval(mins => $1))
                    -- live (call.started may still wait for the lifecycle), no hang-up sent
                 OR (calls.status IN ('queued', 'ringing', 'in_progress', 'forwarding')
                     AND ended_marker.id IS NULL
                     AND calls.updated_at < now() - make_interval(mins => $2))
                  )
              AND (calls.provider_call_id IS NOT NULL
                   OR COALESCE(call_jobs.status, 'none') NOT IN ('pending', 'claimed', 'dialing'))
              AND NOT EXISTS (
                    SELECT 1 FROM call_reports
                    WHERE call_reports.tenant_id = calls.tenant_id AND call_reports.call_id = calls.id
                  )
"""

MISSING_REPORT_RULE = """
 FROM calls
            WHERE calls.status = 'ended' AND calls.report_missing_at IS NULL
              AND calls.updated_at < now() - make_interval(mins => $1)
              AND NOT EXISTS (
                  SELECT 1 FROM call_reports
                  WHERE call_reports.tenant_id = calls.tenant_id AND call_reports.call_id = calls.id
              )
"""


async def find_calls_missing_webhooks(
    database, waiting_minutes: int, in_progress_minutes: int, limit: int
) -> list[dict]:
    """Read oldest silent candidates without row locks or an application transaction."""
    rows = await database.fetch(
        "SELECT calls.id, calls.tenant_id, calls.call_job_id, calls.provider_call_id, calls.status "
        + SILENT_CALL_RULE
        + " ORDER BY calls.updated_at LIMIT $3",
        waiting_minutes,
        in_progress_minutes,
        limit,
    )
    return [dict(row) for row in rows]


async def fail_calls_missing_webhooks(
    connection: asyncpg.Connection,
    waiting_minutes: int,
    in_progress_minutes: int,
    reason: str,
    limit: int,
    *,
    tenant_id: UUID | str | None = None,
    call_id: UUID | str | None = None,
) -> list[dict]:
    """Fail eligible silent calls, optionally rechecking one tenant's candidate under a lock."""
    rows = await connection.fetch(
        "UPDATE calls SET status = 'failed', ended_reason = $3, updated_at = now() WHERE id = ANY(ARRAY(SELECT calls.id "
        + SILENT_CALL_RULE
        + " AND ($5::uuid IS NULL OR calls.tenant_id = $5::uuid) AND ($6::uuid IS NULL OR calls.id = $6::uuid) "
        + " LIMIT $4 FOR UPDATE OF calls SKIP LOCKED)) RETURNING id, tenant_id, call_job_id, provider_call_id",
        waiting_minutes,
        in_progress_minutes,
        reason,
        limit,
        tenant_id,
        call_id,
    )
    return [dict(row) for row in rows]


async def find_reports_missing(database, grace_minutes: int, limit: int) -> list[dict]:
    """Read oldest ended calls still awaiting a report, without changing them."""
    rows = await database.fetch(
        "SELECT calls.id, calls.tenant_id, calls.call_job_id, calls.provider_call_id, calls.status "
        + MISSING_REPORT_RULE
        + " ORDER BY calls.updated_at LIMIT $2",
        grace_minutes,
        limit,
    )
    return [dict(row) for row in rows]


async def mark_reports_missing(
    connection: asyncpg.Connection,
    grace_minutes: int,
    limit: int,
    *,
    tenant_id: UUID | str | None = None,
    call_id: UUID | str | None = None,
) -> list[dict]:
    """Claim report timeouts once while preserving status and the original hang-up clock."""
    rows = await connection.fetch(
        "UPDATE calls SET report_missing_at = now() WHERE id = ANY(ARRAY(SELECT calls.id "
        + MISSING_REPORT_RULE
        + " AND ($3::uuid IS NULL OR calls.tenant_id = $3::uuid) AND ($4::uuid IS NULL OR calls.id = $4::uuid) "
        + " LIMIT $2 FOR UPDATE OF calls SKIP LOCKED)) RETURNING id, tenant_id, call_job_id, started_at, ended_at, ended_reason",
        grace_minutes,
        limit,
        tenant_id,
        call_id,
    )
    return [dict(row) for row in rows]


async def insert_provider_ended_marker(tenant_id, connection, call_id, raw_payload: dict) -> bool:
    """Claim the API's end marker only for an unlocked live call of this tenant."""
    marker = await connection.fetchval(
        """
        WITH live_call AS (
            SELECT id, tenant_id FROM calls WHERE tenant_id = $1 AND id = $2
              AND status IN ('queued', 'ringing', 'in_progress', 'forwarding')
            FOR UPDATE SKIP LOCKED
        )
        INSERT INTO inbox_events (provider, provider_event_key, message_type, raw_payload, tenant_id)
        SELECT 'vapi', 'call-event:' || live_call.id::text || ':call.ended', 'call.ended', $3::jsonb, live_call.tenant_id
        FROM live_call ON CONFLICT (provider, provider_event_key) DO NOTHING RETURNING id
        """,
        tenant_id,
        call_id,
        raw_payload,
    )
    return marker is not None


async def touch_active_call(tenant_id, connection, call_id, expected_status: str) -> bool:
    """Restart a provider-active call's timeout only if its selected status still matches."""
    result = await connection.execute(
        "UPDATE calls SET updated_at = now() WHERE tenant_id = $1 AND id = $2 AND status = $3",
        tenant_id,
        call_id,
        expected_status,
    )
    return result == "UPDATE 1"
