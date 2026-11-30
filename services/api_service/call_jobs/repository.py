"""
SQL to READ call jobs.

Creating jobs is NOT done here: every job is created through the shared
application scheduling interface (`shared/scheduling/call_scheduler.py`),
so the job row and its `call_job.scheduled` event are always saved together.
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def list_call_jobs(
    database: Database, tenant_id: UUID, status: str | None, limit: int, campaign_id: UUID | None = None
) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT * FROM call_jobs
        WHERE tenant_id = $1
          AND ($2::text IS NULL OR status = $2)
          AND ($3::uuid IS NULL OR campaign_id = $3)
        ORDER BY scheduled_at DESC
        LIMIT $4
        """,
        tenant_id,
        status,
        campaign_id,
        limit,
    )
