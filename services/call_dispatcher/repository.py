"""Keep the dispatcher's public repository API while SQL lives with its concern.

Callers supply transaction connections for changes that must commit with an
outbox event. The facade never opens an extra transaction or changes the order
of the underlying SQL operations.
"""

from datetime import date, datetime

from uuid import UUID

import asyncpg

from shared.database.connection import Database
from services.call_dispatcher import (
    call_job_repository,
    call_repository,
    dial_attempt_repository,
    eligibility_repository,
)


def row_to_dict(row: asyncpg.Record | None) -> dict | None:
    """Return a plain mapping for callers that should not depend on asyncpg."""
    return dict(row) if row is not None else None


class DispatchRepository:
    """Provide the established dispatcher API over focused SQL modules."""

    def __init__(self, database: Database):
        self.database = database

    async def claim_job(self, job_id: str, tenant_id: str, slack_seconds: float) -> dict | None:
        return await call_job_repository.claim_job(tenant_id, self.database, job_id, slack_seconds)

    async def lock_tenant(self, connection: asyncpg.Connection, tenant_id: str | UUID) -> dict | None:
        return await eligibility_repository.lock_tenant(tenant_id, connection)

    async def find_customer(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        customer_id: str | UUID,
    ) -> dict | None:
        return await eligibility_repository.find_customer(tenant_id, connection, customer_id)

    async def count_dials_between(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        start: datetime,
        end: datetime,
    ) -> int:
        return await eligibility_repository.count_dials_between(tenant_id, connection, start, end)

    async def count_live_outbound_calls(self, connection: asyncpg.Connection, tenant_id: str | UUID) -> int:
        return await eligibility_repository.count_live_outbound_calls(tenant_id, connection)

    async def find_outbound_phone_number(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
    ) -> dict | None:
        return await eligibility_repository.find_outbound_phone_number(tenant_id, connection)

    async def find_agent_config(
        self,
        tenant_id: str | UUID,
        agent_config_id: str | UUID | None,
    ) -> dict | None:
        return await eligibility_repository.find_agent_config(tenant_id, self.database, agent_config_id)

    async def block_job(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        job_id: str | UUID,
        reason: str,
    ) -> None:
        return await call_job_repository.block_job(tenant_id, connection, job_id, reason)

    async def defer_job(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        job_id: str | UUID,
        reason: str,
        next_attempt_at: datetime,
    ) -> None:
        return await call_job_repository.defer_job(tenant_id, connection, job_id, reason, next_attempt_at)

    async def remember_quota_alert(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        quota_day: date,
    ) -> bool:
        return await eligibility_repository.remember_quota_alert(tenant_id, connection, quota_day)

    async def start_dialing(
        self,
        connection: asyncpg.Connection,
        job: dict,
        attempt: int,
        dial_idempotency_key: str,
        customer_phone: str,
        tenant_phone_number: str | None,
        agent_config_id: str | UUID | None,
    ) -> str:
        return await dial_attempt_repository.start_dialing(
            job["tenant_id"],
            connection,
            job,
            attempt,
            dial_idempotency_key,
            customer_phone,
            tenant_phone_number,
            agent_config_id,
        )

    async def mark_dialed(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        job_id: str | UUID,
        call_id: str | UUID | None,
        dial_idempotency_key: str,
        provider_call_id: str,
    ) -> bool:
        return await dial_attempt_repository.mark_dialed(
            tenant_id, connection, job_id, call_id, dial_idempotency_key, provider_call_id
        )

    async def reschedule_after_failure(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        job_id: str | UUID,
        dial_idempotency_key: str,
        error: str,
        next_attempt_at: datetime,
    ) -> None:
        return await dial_attempt_repository.reschedule_after_failure(
            tenant_id, connection, job_id, dial_idempotency_key, error, next_attempt_at
        )

    async def mark_job_failed(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        job_id: str | UUID,
        call_id: str | UUID | None,
        dial_idempotency_key: str | None,
        error: str,
    ) -> None:
        return await dial_attempt_repository.mark_job_failed(
            tenant_id, connection, job_id, call_id, dial_idempotency_key, error
        )

    async def finish_dial_attempt(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        dial_idempotency_key: str,
        status: str,
        provider_call_id: str | None,
        error: str | None,
    ) -> None:
        return await dial_attempt_repository.finish_dial_attempt(
            tenant_id, connection, dial_idempotency_key, status, provider_call_id, error
        )

    async def find_stale_dialing_jobs(self, older_than_seconds: int, limit: int) -> list[dict]:
        return await call_job_repository.find_stale_dialing_jobs(self.database, older_than_seconds, limit)

    async def lock_job_if_dialing(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        job_id: str | UUID,
        dial_idempotency_key: str,
    ) -> dict | None:
        return await call_job_repository.lock_job_if_dialing(
            tenant_id, connection, job_id, dial_idempotency_key
        )

    async def lock_stuck_claimed_jobs(
        self,
        connection: asyncpg.Connection,
        stuck_minutes: int,
        limit: int,
    ) -> list[dict]:
        return await call_job_repository.lock_stuck_claimed_jobs(connection, stuck_minutes, limit)

    async def reset_claimed_job(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        job_id: str | UUID,
    ) -> dict | None:
        return await call_job_repository.reset_claimed_job(tenant_id, connection, job_id)

    async def fail_undialed_call(
        self,
        connection: asyncpg.Connection,
        tenant_id: str | UUID,
        call_id: str | UUID,
    ) -> bool:
        return await call_job_repository.fail_undialed_call(tenant_id, connection, call_id)

    async def fail_calls_missing_webhooks(
        self,
        connection: asyncpg.Connection,
        waiting_minutes: int,
        in_progress_minutes: int,
        reason: str,
        limit: int,
    ) -> list[dict]:
        return await call_repository.fail_calls_missing_webhooks(
            connection, waiting_minutes, in_progress_minutes, reason, limit
        )

    async def mark_reports_missing(
        self, connection: asyncpg.Connection, grace_minutes: int, limit: int
    ) -> list[dict]:
        """Expose the atomic report-timeout claim on the caller's transaction."""
        return await call_repository.mark_reports_missing(connection, grace_minutes, limit)
