"""
All SQL of the call dispatcher lives here (the dispatcher logic has no SQL).

Keeping SQL in one "repository" class makes the dispatcher easy to read
and easy to test (Single Responsibility from SOLID).

TENANT SCOPE: every query filters by `tenant_id` - a job of tenant A can never
touch a customer, phone number or call of tenant B.

Methods that take a `connection` must be called inside
`async with database.transaction() as connection:` so they are saved
together with the outbox event.
"""

from datetime import date, datetime

import asyncpg

from shared.database.connection import Database


def row_to_dict(row: asyncpg.Record | None) -> dict | None:
    if row is None:
        return None
    return dict(row)


class DispatchRepository:
    def __init__(self, database: Database):
        self.database = database

    # ------------------------------------------------------------------
    # 1. Atomic claim
    # ------------------------------------------------------------------
    async def claim_job(self, job_id: str, tenant_id: str, slack_seconds: float) -> dict | None:
        """
        Move ONE job from 'pending' to 'claimed'. Returns the job, or None if it is not claimable.

        A single UPDATE ... WHERE status = 'pending' is atomic: if the same task
        is delivered twice at the same moment, only one UPDATE finds the row
        still 'pending'. The other one gets None -> HTTP 409, nothing dialed twice.
        `slack_seconds` tolerates small clock differences between machines.
        """
        row = await self.database.fetchrow(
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
        return row_to_dict(row)

    # ------------------------------------------------------------------
    # 2. Facts for the eligibility rules
    # ------------------------------------------------------------------
    async def lock_tenant(self, connection: asyncpg.Connection, tenant_id) -> dict | None:
        """
        Read the tenant row and LOCK it until the transaction ends.

        Two dispatches of the same tenant therefore check quota/concurrency one
        after the other, so they cannot both squeeze in "the last free slot".
        """
        row = await connection.fetchrow("SELECT * FROM tenants WHERE id = $1 FOR UPDATE", tenant_id)
        return row_to_dict(row)

    async def find_customer(self, connection: asyncpg.Connection, tenant_id, customer_id) -> dict | None:
        row = await connection.fetchrow(
            """
            SELECT id, full_name, phone_number, do_not_call, consent_status, timezone
            FROM customers
            WHERE id = $1 AND tenant_id = $2
            """,
            customer_id,
            tenant_id,
        )
        return row_to_dict(row)

    async def count_dials_between(self, connection: asyncpg.Connection, tenant_id, start: datetime, end: datetime) -> int:
        """Dial attempts of this tenant in [start, end) - the daily quota counter."""
        return await connection.fetchval(
            """
            SELECT count(*) FROM dial_attempts
            WHERE tenant_id = $1 AND started_at >= $2 AND started_at < $3
            """,
            tenant_id,
            start,
            end,
        )

    async def count_live_outbound_calls(self, connection: asyncpg.Connection, tenant_id) -> int:
        return await connection.fetchval(
            """
            SELECT count(*) FROM calls
            WHERE tenant_id = $1
              AND direction = 'outbound'
              AND status IN ('queued', 'ringing', 'in_progress')
            """,
            tenant_id,
        )

    async def find_outbound_phone_number(self, connection: asyncpg.Connection, tenant_id) -> dict | None:
        """The tenant's caller id: an 'outbound' line if it has one, else a 'both' line."""
        row = await connection.fetchrow(
            """
            SELECT phone_number, provider_phone_number_id
            FROM tenant_phone_numbers
            WHERE tenant_id = $1 AND purpose IN ('outbound', 'both')
            ORDER BY (purpose = 'outbound') DESC, created_at
            LIMIT 1
            """,
            tenant_id,
        )
        return row_to_dict(row)

    async def find_agent_config(self, tenant_id, agent_config_id) -> dict | None:
        """The job's own agent config, else the tenant's default one, else the tenant's newest one."""
        if agent_config_id is not None:
            row = await self.database.fetchrow(
                "SELECT * FROM agent_configs WHERE id = $1 AND tenant_id = $2", agent_config_id, tenant_id
            )
            if row is not None:
                return dict(row)

        row = await self.database.fetchrow(
            """
            SELECT * FROM agent_configs
            WHERE tenant_id = $1
            ORDER BY is_default DESC, created_at DESC
            LIMIT 1
            """,
            tenant_id,
        )
        return row_to_dict(row)

    # ------------------------------------------------------------------
    # 3. Outcomes of the eligibility check
    # ------------------------------------------------------------------
    async def block_job(self, connection: asyncpg.Connection, tenant_id, job_id, reason: str) -> None:
        await connection.execute(
            """
            UPDATE call_jobs SET status = 'blocked', last_error = $3, updated_at = now()
            WHERE id = $1 AND tenant_id = $2
            """,
            job_id,
            tenant_id,
            reason,
        )

    async def defer_job(self, connection: asyncpg.Connection, tenant_id, job_id, reason: str, next_attempt_at: datetime) -> None:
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

    async def remember_quota_alert(self, connection: asyncpg.Connection, tenant_id, quota_day: date) -> bool:
        """True only the FIRST time per tenant and day -> we raise one alert, not one per job."""
        inserted = await connection.fetchval(
            """
            INSERT INTO dispatch_quota_alerts (tenant_id, quota_day) VALUES ($1, $2)
            ON CONFLICT DO NOTHING
            RETURNING tenant_id
            """,
            tenant_id,
            quota_day,
        )
        return inserted is not None

    # ------------------------------------------------------------------
    # 4. Dialing (duplicate-dial protection)
    # ------------------------------------------------------------------
    async def start_dialing(
        self,
        connection: asyncpg.Connection,
        job: dict,
        attempt: int,
        dial_idempotency_key: str,
        customer_phone: str,
        tenant_phone_number: str | None,
        agent_config_id,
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
                job["tenant_id"],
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
                job["tenant_id"],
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
            job["tenant_id"],
            attempt,
            dial_idempotency_key,
            call_id,
        )
        await connection.execute(
            """
            INSERT INTO dial_attempts (tenant_id, call_job_id, call_id, attempt, dial_idempotency_key)
            VALUES ($1, $2, $3, $4, $5)
            """,
            job["tenant_id"],
            job["id"],
            call_id,
            attempt,
            dial_idempotency_key,
        )
        return str(call_id)

    async def mark_dialed(
        self, connection: asyncpg.Connection, tenant_id, job_id, call_id, dial_idempotency_key: str, provider_call_id: str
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
        await self.finish_dial_attempt(connection, tenant_id, dial_idempotency_key, "dialed", provider_call_id, None)
        return True

    async def reschedule_after_failure(
        self, connection: asyncpg.Connection, tenant_id, job_id, dial_idempotency_key: str, error: str, next_attempt_at: datetime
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
            await self.finish_dial_attempt(connection, tenant_id, dial_idempotency_key, "failed", None, error)

    async def mark_job_failed(
        self, connection: asyncpg.Connection, tenant_id, job_id, call_id, dial_idempotency_key: str | None, error: str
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
            await self.finish_dial_attempt(connection, tenant_id, dial_idempotency_key, "failed", None, error)

    async def finish_dial_attempt(
        self, connection: asyncpg.Connection, tenant_id, dial_idempotency_key: str, status: str,
        provider_call_id: str | None, error: str | None,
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

    # ------------------------------------------------------------------
    # 5. Repair jobs (called by the scheduler through HTTP)
    # ------------------------------------------------------------------
    async def find_stale_dialing_jobs(self, older_than_seconds: int, limit: int) -> list[dict]:
        """Jobs stuck in 'dialing': we do not know whether the provider placed the call."""
        rows = await self.database.fetch(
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

    async def lock_job_if_dialing(self, connection: asyncpg.Connection, tenant_id, job_id, dial_idempotency_key: str) -> dict | None:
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
        return row_to_dict(row)

    async def reset_stuck_claimed_jobs(self, connection: asyncpg.Connection, stuck_minutes: int, limit: int) -> list[dict]:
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

    async def fail_calls_missing_webhooks(
        self, connection: asyncpg.Connection, waiting_minutes: int, in_progress_minutes: int, reason: str, limit: int
    ) -> list[dict]:
        """
        Calls that stopped getting webhooks -> 'failed'.

        - queued / ringing for longer than `waiting_minutes`
        - in_progress for longer than `in_progress_minutes` (real conversations can be long)
        - ended (hung up) for longer than `waiting_minutes` without its end-of-call report:
          the report normally follows within seconds, and only the report finalizes a call
        Calls of jobs that are still being (re)dialed and never reached the
        provider are skipped: no webhook can ever come for them yet.

        Calls whose end-of-call report is already saved (call_reports) are skipped too:
        the API stored it, only the call-lifecycle worker has not finalized it yet
        (e.g. it is down or behind). Failing such a call would throw the good report
        away - the lifecycle ignores a report for a 'failed' call.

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
                     OR (calls.status IN ('queued', 'ringing', 'in_progress')
                         AND ended_marker.id IS NULL
                         AND calls.updated_at < now() - make_interval(mins => $2))
                        -- hung up, but the end-of-call report never came
                     OR (calls.status = 'ended'
                         AND calls.updated_at < now() - make_interval(mins => $1))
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
