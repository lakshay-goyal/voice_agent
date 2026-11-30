"""
SQL used by the workflow engine (nothing else lives here).

Every query filters by tenant_id: the tenant always comes from the event
envelope, which the API set from TRUSTED data (store id -> tenant
integration, tenant API key ...). A customer id inside a payload is only
used after we checked it belongs to that same tenant.
"""

from uuid import UUID

import asyncpg


async def find_customer(
    connection: asyncpg.Connection, tenant_id: str, customer_id: UUID
) -> asyncpg.Record | None:
    """The customer row, or None if it does not exist IN THIS TENANT."""
    return await connection.fetchrow(
        """
        SELECT id, full_name, phone_number, do_not_call
        FROM customers
        WHERE tenant_id = $1 AND id = $2
        """,
        UUID(tenant_id),
        customer_id,
    )


async def find_default_agent_config_id(connection: asyncpg.Connection, tenant_id: str) -> UUID | None:
    """The tenant's default (active) agent config. Migration 003 allows at most one."""
    return await connection.fetchval(
        "SELECT id FROM agent_configs WHERE tenant_id = $1 AND is_default LIMIT 1",
        UUID(tenant_id),
    )


async def agent_config_belongs_to_tenant(
    connection: asyncpg.Connection, tenant_id: str, agent_config_id: UUID
) -> bool:
    found_id = await connection.fetchval(
        "SELECT id FROM agent_configs WHERE tenant_id = $1 AND id = $2",
        UUID(tenant_id),
        agent_config_id,
    )
    return found_id is not None


async def find_tenant_billing_email(connection: asyncpg.Connection, tenant_id: str) -> str | None:
    return await connection.fetchval("SELECT billing_email FROM tenants WHERE id = $1", UUID(tenant_id))


async def lock_campaign(
    connection: asyncpg.Connection, tenant_id: str, campaign_id: UUID
) -> asyncpg.Record | None:
    """
    Read the campaign and lock its row until the transaction ends.

    The lock means two workers can never launch the same campaign at the same time.
    """
    return await connection.fetchrow(
        """
        SELECT id, name, agent_config_id, reason, start_at, status
        FROM campaigns
        WHERE tenant_id = $1 AND id = $2
        FOR UPDATE
        """,
        UUID(tenant_id),
        campaign_id,
    )


async def save_audience_member(
    connection: asyncpg.Connection,
    tenant_id: str,
    campaign_id: UUID,
    customer_id: UUID,
    call_job_id: UUID | None,
    status: str,
) -> None:
    """Insert or update one campaign_audience row ('scheduled' or 'skipped')."""
    await connection.execute(
        """
        INSERT INTO campaign_audience (campaign_id, tenant_id, customer_id, call_job_id, status)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (campaign_id, customer_id)
        DO UPDATE SET call_job_id = EXCLUDED.call_job_id, status = EXCLUDED.status, updated_at = now()
        WHERE campaign_audience.tenant_id = EXCLUDED.tenant_id
        """,
        campaign_id,
        UUID(tenant_id),
        customer_id,
        call_job_id,
        status,
    )


async def mark_campaign_launched(connection: asyncpg.Connection, tenant_id: str, campaign_id: UUID) -> None:
    await connection.execute(
        """
        UPDATE campaigns
        SET status = 'launched', launched_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        UUID(tenant_id),
        campaign_id,
    )


async def find_call_job(
    connection: asyncpg.Connection, tenant_id: str, call_job_id: UUID
) -> asyncpg.Record | None:
    """The call job (with its redial counters), or None if it does not exist IN THIS TENANT."""
    return await connection.fetchrow(
        """
        SELECT id, customer_id, agent_config_id, campaign_id, reason, redial_of_job_id, redial_number
        FROM call_jobs
        WHERE tenant_id = $1 AND id = $2
        """,
        UUID(tenant_id),
        call_job_id,
    )
