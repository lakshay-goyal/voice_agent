"""SQL for campaigns and campaign_audience (every query is filtered by tenant_id)."""

from datetime import datetime
from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def insert_campaign(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    name: str,
    reason: str,
    agent_config_id: UUID | None,
    start_at: datetime | None,
) -> asyncpg.Record:
    return await connection.fetchrow(
        """
        INSERT INTO campaigns (tenant_id, name, reason, agent_config_id, start_at)
        VALUES ($1, $2, $3, $4, COALESCE($5, now()))
        RETURNING *
        """,
        tenant_id,
        name,
        reason,
        agent_config_id,
        start_at,
    )


async def insert_audience(
    connection: asyncpg.Connection, tenant_id: UUID, campaign_id: UUID, customer_ids: list[UUID]
) -> None:
    """One 'pending' row per customer. unnest() turns the id list into rows (one insert, not N)."""
    await connection.execute(
        """
        INSERT INTO campaign_audience (campaign_id, tenant_id, customer_id)
        SELECT $1, $2, customer_id FROM unnest($3::uuid[]) AS customer_id
        """,
        campaign_id,
        tenant_id,
        customer_ids,
    )


# Shared SELECT for list + detail: the campaign plus two small counters.
CAMPAIGN_WITH_COUNTS = """
    SELECT c.*,
           COUNT(a.customer_id) AS audience_size,
           COUNT(a.call_job_id) AS scheduled_jobs
    FROM campaigns c
    LEFT JOIN campaign_audience a ON a.campaign_id = c.id AND a.tenant_id = c.tenant_id
"""


async def list_campaigns(database: Database, tenant_id: UUID, limit: int) -> list[asyncpg.Record]:
    return await database.fetch(
        CAMPAIGN_WITH_COUNTS
        + """
        WHERE c.tenant_id = $1
        GROUP BY c.id
        ORDER BY c.created_at DESC
        LIMIT $2
        """,
        tenant_id,
        limit,
    )


async def get_campaign(database: Database, tenant_id: UUID, campaign_id: UUID) -> asyncpg.Record | None:
    return await database.fetchrow(
        CAMPAIGN_WITH_COUNTS
        + """
        WHERE c.tenant_id = $1 AND c.id = $2
        GROUP BY c.id
        """,
        tenant_id,
        campaign_id,
    )


async def list_audience(database: Database, tenant_id: UUID, campaign_id: UUID) -> list[asyncpg.Record]:
    """Each audience member with the status of its call job (filled in by the workflow engine)."""
    return await database.fetch(
        """
        SELECT a.customer_id, cu.full_name, a.status, a.call_job_id,
               j.status AS call_job_status, j.call_id
        FROM campaign_audience a
        JOIN customers cu ON cu.id = a.customer_id AND cu.tenant_id = a.tenant_id
        LEFT JOIN call_jobs j ON j.id = a.call_job_id AND j.tenant_id = a.tenant_id
        WHERE a.tenant_id = $1 AND a.campaign_id = $2
        ORDER BY cu.full_name
        """,
        tenant_id,
        campaign_id,
    )
