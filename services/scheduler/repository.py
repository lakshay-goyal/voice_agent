"""
SQL used by the scheduler (nothing else lives here).

Two kinds of queries:
  1. bookkeeping for `scheduled_job_runs` (a platform table, no tenant)
  2. the queries of the local SQL jobs. These jobs work for EVERY tenant,
     so the "find" queries scan all tenants, but every row they return
     carries its tenant_id and every UPDATE / DELETE / event uses it.
"""

from datetime import datetime
from uuid import UUID

import asyncpg

from shared.database.connection import Database


# ----------------------------------------------------------------------
# 1. scheduled_job_runs
# ----------------------------------------------------------------------
async def try_acquire_job_lock(connection: asyncpg.Connection, lock_key: str) -> bool:
    """Acquire a session lock; the runner must release it on this same connection."""
    return bool(await connection.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", lock_key))


async def release_job_lock(connection: asyncpg.Connection, lock_key: str) -> None:
    """Release the lock even when a scheduled job fails."""
    await connection.execute("SELECT pg_advisory_unlock(hashtext($1))", lock_key)


async def fetch_last_started_at(connection: asyncpg.Connection, job_name: str) -> datetime | None:
    return await connection.fetchval(
        "SELECT max(started_at) FROM scheduled_job_runs WHERE job_name = $1",
        job_name,
    )


async def fetch_last_started_at_for_all_jobs(database: Database) -> dict[str, datetime]:
    rows = await database.fetch(
        "SELECT job_name, max(started_at) AS last_started_at FROM scheduled_job_runs GROUP BY job_name"
    )
    return {row["job_name"]: row["last_started_at"] for row in rows}


async def insert_job_run(connection: asyncpg.Connection, job_name: str, triggered_by: str) -> int:
    return await connection.fetchval(
        """
        INSERT INTO scheduled_job_runs (job_name, status, triggered_by)
        VALUES ($1, 'running', $2)
        RETURNING id
        """,
        job_name,
        triggered_by,
    )


async def finish_job_run(
    connection: asyncpg.Connection, run_id: int, status: str, details: dict
) -> asyncpg.Record:
    return await connection.fetchrow(
        """
        UPDATE scheduled_job_runs
        SET status = $2, details = $3, finished_at = now()
        WHERE id = $1
        RETURNING *
        """,
        run_id,
        status,
        details,
    )


async def fetch_latest_run_per_job(database: Database) -> dict[str, asyncpg.Record]:
    rows = await database.fetch(
        """
        SELECT DISTINCT ON (job_name) *
        FROM scheduled_job_runs
        ORDER BY job_name, started_at DESC
        """
    )
    return {row["job_name"]: row for row in rows}


# ----------------------------------------------------------------------
# 2a. sweep_stuck_tools
# ----------------------------------------------------------------------
async def find_stuck_tool_invocations(
    database: Database, stuck_minutes: int, limit: int
) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT id, tenant_id
        FROM tool_invocations
        WHERE status = 'requested'
          AND started_at < now() - make_interval(mins => $1)
        ORDER BY started_at
        LIMIT $2
        """,
        stuck_minutes,
        limit,
    )


async def mark_tool_invocation_timed_out(
    connection: asyncpg.Connection, tenant_id: UUID, tool_invocation_id: UUID, error_message: str
) -> asyncpg.Record | None:
    """
    requested -> failed. Returns None if the row changed meanwhile
    (the tool finished just now), so we never overwrite a real result.
    """
    return await connection.fetchrow(
        """
        UPDATE tool_invocations
        SET status = 'failed', error_message = $3, finished_at = now()
        WHERE tenant_id = $1 AND id = $2 AND status = 'requested'
        RETURNING id, tenant_id, call_id, tool_name, started_at, finished_at
        """,
        tenant_id,
        tool_invocation_id,
        error_message,
    )


# ----------------------------------------------------------------------
# 2b. requeue_overdue_jobs
# ----------------------------------------------------------------------
async def find_overdue_pending_call_jobs(
    database: Database, overdue_seconds: int, limit: int
) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT id, tenant_id, customer_id, scheduled_at, reason, campaign_id
        FROM call_jobs
        WHERE status = 'pending'
          AND scheduled_at < now() - make_interval(secs => $1)
        ORDER BY scheduled_at
        LIMIT $2
        """,
        overdue_seconds,
        limit,
    )


# ----------------------------------------------------------------------
# 2c. dead_letter_alerts
# ----------------------------------------------------------------------
async def fetch_unreplayed_dead_letter_stats(database: Database) -> asyncpg.Record:
    return await database.fetchrow(
        """
        SELECT count(*) AS unreplayed_count, max(id) AS newest_id
        FROM dead_letter_events
        WHERE replayed_at IS NULL
        """
    )


async def fetch_last_alerted_dead_letter_id(database: Database, job_name: str) -> int | None:
    """The newest dead-letter id we already alerted about (stored in the job run details)."""
    return await database.fetchval(
        """
        SELECT (details->>'alerted_up_to_dead_letter_id')::bigint
        FROM scheduled_job_runs
        WHERE job_name = $1
          AND status = 'succeeded'
          AND details ? 'alerted_up_to_dead_letter_id'
        ORDER BY started_at DESC
        LIMIT 1
        """,
        job_name,
    )


async def summarize_new_dead_letters(database: Database, after_id: int) -> list[asyncpg.Record]:
    """Unreplayed dead letters newer than `after_id`, grouped by tenant and consumer."""
    return await database.fetch(
        """
        SELECT tenant_id, consumer_name, count(*) AS dead_letter_count
        FROM dead_letter_events
        WHERE replayed_at IS NULL AND id > $1
        GROUP BY tenant_id, consumer_name
        ORDER BY consumer_name
        """,
        after_id,
    )


# ----------------------------------------------------------------------
# 2d. retention_cleanup
# ----------------------------------------------------------------------
async def list_tenant_retention_settings(database: Database) -> list[asyncpg.Record]:
    return await database.fetch(
        "SELECT id, audit_retention_days, artifact_retention_days, memory_retention_days FROM tenants ORDER BY id"
    )


async def delete_old_audit_log(database: Database, tenant_id: UUID, retention_days: int) -> str:
    return await database.execute(
        "DELETE FROM audit_log WHERE tenant_id = $1 AND occurred_at < now() - make_interval(days => $2)",
        tenant_id,
        retention_days,
    )


async def delete_old_inbox_events(database: Database, tenant_id: UUID | None, retention_days: int) -> str:
    """tenant_id None = rows saved before the tenant was known (inbox tenant is nullable)."""
    return await database.execute(
        """
        DELETE FROM inbox_events
        WHERE tenant_id IS NOT DISTINCT FROM $1
          AND received_at < now() - make_interval(days => $2)
        """,
        tenant_id,
        retention_days,
    )


async def delete_old_processed_events(database: Database, tenant_id: UUID | None, retention_days: int) -> str:
    """tenant_id None = rows written without a tenant (processed_events tenant is nullable)."""
    return await database.execute(
        """
        DELETE FROM processed_events
        WHERE tenant_id IS NOT DISTINCT FROM $1
          AND processed_at < now() - make_interval(days => $2)
        """,
        tenant_id,
        retention_days,
    )


async def delete_old_customer_emails(database: Database, tenant_id: UUID, retention_days: int) -> str:
    """Counted from the day WE saved it: received_at comes from the mail vendor and may be wrong."""
    return await database.execute(
        "DELETE FROM customer_emails WHERE tenant_id = $1 AND created_at < now() - make_interval(days => $2)",
        tenant_id,
        retention_days,
    )


async def delete_old_customer_memories(database: Database, tenant_id: UUID, retention_days: int) -> str:
    """Counted from the day it happened (the call or the note)."""
    return await database.execute(
        "DELETE FROM customer_memories WHERE tenant_id = $1 AND occurred_at < now() - make_interval(days => $2)",
        tenant_id,
        retention_days,
    )


async def clear_private_tool_results(
    database: Database, tenant_id: UUID, tool_names: list[str], replacement: dict, age_hours: int
) -> str:
    """Remove copied customer text; the row stays, because usage and audit refer to it."""
    return await database.execute(
        """
        UPDATE tool_invocations
        SET result = $3
        WHERE tenant_id = $1 AND tool_name = ANY($2::text[])
          AND finished_at < now() - make_interval(hours => $4)
          AND result IS NOT NULL AND result <> $3
        """,
        tenant_id,
        tool_names,
        replacement,
        age_hours,
    )


async def delete_old_job_runs(database: Database, retention_days: int, alert_job_name: str) -> str:
    """
    Prune the platform's own job history (no tenant), but never what other code still reads:
      - the newest succeeded run of every job, so a paused job keeps its last known result;
      - the newest run that remembers `alerted_up_to_dead_letter_id`. Without it the alert
        job would forget what it already reported and alert again for the same dead letters.
        (The same condition as fetch_last_alerted_dead_letter_id: only succeeded runs count.)
    """
    return await database.execute(
        """
        DELETE FROM scheduled_job_runs run
        WHERE run.started_at < now() - make_interval(days => $1)
          AND run.id NOT IN (
                SELECT DISTINCT ON (job_name) id
                FROM scheduled_job_runs
                WHERE status = 'succeeded'
                ORDER BY job_name, started_at DESC, id DESC
          )
          AND run.id NOT IN (
                SELECT id
                FROM (
                    SELECT id
                    FROM scheduled_job_runs
                    WHERE job_name = $2 AND status = 'succeeded'
                      AND details ? 'alerted_up_to_dead_letter_id'
                    ORDER BY started_at DESC, id DESC
                    LIMIT 1
                ) AS last_alert
          )
        """,
        retention_days,
        alert_job_name,
    )


async def call_artifacts_table_is_ready(database: Database) -> bool:
    """
    call_artifacts is created by another feature's migration (011).
    Until it exists (with the columns we need) the cleanup simply skips it.
    """
    table_name = await database.fetchval("SELECT to_regclass('public.call_artifacts')::text")
    if table_name is None:
        return False
    needed_columns = await database.fetchval(
        """
        SELECT count(*)
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'call_artifacts'
          AND column_name IN ('tenant_id', 'created_at')
        """
    )
    return needed_columns == 2


async def find_expired_call_artifacts(
    database: Database, tenant_id: UUID, retention_days: int, limit: int
) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT id, tenant_id, storage_key FROM call_artifacts
        WHERE tenant_id = $1 AND created_at < now() - make_interval(days => $2)
        ORDER BY created_at, id LIMIT $3
        """,
        tenant_id,
        retention_days,
        limit,
    )


async def delete_call_artifact_row(
    database: Database, tenant_id: UUID, artifact_id: UUID, storage_key: str
) -> bool:
    status = await database.execute(
        "DELETE FROM call_artifacts WHERE tenant_id = $1 AND id = $2 AND storage_key = $3",
        tenant_id,
        artifact_id,
        storage_key,
    )
    return status == "DELETE 1"
