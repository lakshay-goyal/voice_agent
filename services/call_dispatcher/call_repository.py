"""SQL for silent-call failures and missing-report markers."""

import asyncpg


async def fail_calls_missing_webhooks(
    connection: asyncpg.Connection,
    waiting_minutes: int,
    in_progress_minutes: int,
    reason: str,
    limit: int,
) -> list[dict]:
    """
    Calls that stopped getting webhooks -> 'failed'.

    - queued / ringing for longer than `waiting_minutes`
    - in_progress / forwarding for longer than `in_progress_minutes`
    Ended calls are marked separately; only lifecycle decides their outcome.
    Calls of jobs that are still being (re)dialed and never reached the
    provider are skipped: no webhook can ever come for them yet.

    Calls whose end-of-call report is already saved (call_reports) are skipped too:
    the API stored it, only the call-lifecycle worker has not finalized it yet
    (e.g. it is down or behind). Failing such a call would throw the good report
    away - a late report preserves the first outcome and billed duration.

    The same "lifecycle may be behind" rule applies to the live statuses: the API
    does not write in_progress / ended itself, the lifecycle does when it reads
    call.started / call.ended. The API leaves an inbox marker row the moment it
    sends each of these events (key 'call-event:<call id>:<event type>', built by
    api_service/webhooks/normalizer.py::build_call_event_key). So a call that
    still says queued / ringing but whose call.started was sent is treated as live
    (the long timeout), and a call whose call.ended was sent is never failed as
    "silent" before the lifecycle has marked it ended.
    """
    rows = await connection.fetch(
        """
        UPDATE calls
        SET status = 'failed', ended_reason = $3, updated_at = now()
        WHERE id IN (
            SELECT calls.id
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
            LIMIT $4
            FOR UPDATE OF calls SKIP LOCKED
        )
        RETURNING id, tenant_id, call_job_id, provider_call_id
        """,
        waiting_minutes,
        in_progress_minutes,
        reason,
        limit,
    )
    return [dict(row) for row in rows]


async def mark_reports_missing(connection: asyncpg.Connection, grace_minutes: int, limit: int) -> list[dict]:
    """Claim hung-up calls without reports once, preserving their hang-up clock and status."""
    rows = await connection.fetch(
        """
        UPDATE calls
        SET report_missing_at = now()
        WHERE id IN (
            SELECT calls.id FROM calls
            WHERE calls.status = 'ended' AND calls.report_missing_at IS NULL
              AND calls.updated_at < now() - make_interval(mins => $1)
              AND NOT EXISTS (
                  SELECT 1 FROM call_reports
                  WHERE call_reports.tenant_id = calls.tenant_id AND call_reports.call_id = calls.id
              )
            LIMIT $2 FOR UPDATE OF calls SKIP LOCKED
        )
        RETURNING id, tenant_id, call_job_id, started_at, ended_at, ended_reason
        """,
        grace_minutes,
        limit,
    )
    return [dict(row) for row in rows]
