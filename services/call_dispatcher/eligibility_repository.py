"""Tenant-scoped facts used to decide whether an outbound call is allowed."""

from datetime import date, datetime

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def lock_tenant(tenant_id: str | UUID, connection: asyncpg.Connection) -> dict | None:
    """
    Read the tenant row and LOCK it until the transaction ends.

    Two dispatches of the same tenant therefore check quota/concurrency one
    after the other, so they cannot both squeeze in "the last free slot".
    """
    row = await connection.fetchrow("SELECT * FROM tenants WHERE id = $1 FOR UPDATE", tenant_id)
    return dict(row) if row is not None else None


async def find_customer(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    customer_id: str | UUID,
) -> dict | None:
    row = await connection.fetchrow(
        """
        SELECT id, full_name, phone_number, do_not_call, consent_status, timezone
        FROM customers
        WHERE id = $1 AND tenant_id = $2
        """,
        customer_id,
        tenant_id,
    )
    return dict(row) if row is not None else None


async def count_dials_between(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    start: datetime,
    end: datetime,
) -> int:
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


async def count_live_outbound_calls(tenant_id: str | UUID, connection: asyncpg.Connection) -> int:
    """
    Calls that use one of the tenant's `max_concurrent_calls` slots right now.

    A failed dial keeps its 'queued' calls row for the next attempt. While its job waits
    ('pending', 'claimed', ...) nobody is on the phone, so that row must not use a slot:
    otherwise a few failed dials block the tenant for ever. A 'queued' row still counts when
        - the job is 'dialing': we are dialing now, or the outcome is uncertain
          (reconcile-dials moves the job out of 'dialing' once it knows)
        - the provider gave it a call id: the call is real, whatever the job says
        - it has no job: we cannot tell, so we stay careful
    """
    return await connection.fetchval(
        """
        SELECT count(*) FROM calls
        LEFT JOIN call_jobs ON call_jobs.id = calls.call_job_id AND call_jobs.tenant_id = calls.tenant_id
        WHERE calls.tenant_id = $1
          AND calls.direction = 'outbound'
          AND calls.status IN ('queued', 'ringing', 'in_progress')
          AND (calls.status <> 'queued'
               OR calls.provider_call_id IS NOT NULL
               OR call_jobs.id IS NULL
               OR call_jobs.status = 'dialing')
        """,
        tenant_id,
    )


async def find_outbound_phone_number(tenant_id: str | UUID, connection: asyncpg.Connection) -> dict | None:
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
    return dict(row) if row is not None else None


async def find_agent_config(
    tenant_id: str | UUID,
    database: Database,
    agent_config_id: str | UUID | None,
) -> dict | None:
    """The job's own agent config, else the tenant's default one, else the tenant's newest one."""
    if agent_config_id is not None:
        row = await database.fetchrow(
            "SELECT * FROM agent_configs WHERE id = $1 AND tenant_id = $2", agent_config_id, tenant_id
        )
        if row is not None:
            return dict(row)

    row = await database.fetchrow(
        """
        SELECT * FROM agent_configs
        WHERE tenant_id = $1
        ORDER BY is_default DESC, created_at DESC
        LIMIT 1
        """,
        tenant_id,
    )
    return dict(row) if row is not None else None


async def remember_quota_alert(
    tenant_id: str | UUID,
    connection: asyncpg.Connection,
    quota_day: date,
) -> bool:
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
