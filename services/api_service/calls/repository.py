"""
SQL to READ calls and everything attached to a call (messages, tools, usage, audit).

Every query filters by `tenant_id`: even the child tables (messages, tools,
usage, audit) are filtered again, so a wrong call id can never leak rows of
another tenant.
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def list_calls(
    database: Database, tenant_id: UUID, status: str | None, limit: int, customer_id: UUID | None = None
) -> list[asyncpg.Record]:
    # "$2::text IS NULL OR ..." lets one query handle "filter" and "no filter".
    return await database.fetch(
        """
        SELECT * FROM calls
        WHERE tenant_id = $1
          AND ($2::text IS NULL OR status = $2)
          AND ($3::uuid IS NULL OR customer_id = $3)
        ORDER BY created_at DESC
        LIMIT $4
        """,
        tenant_id, status, customer_id, limit,
    )


async def get_call_by_id(database: Database, tenant_id: UUID, call_id: UUID) -> asyncpg.Record | None:
    return await database.fetchrow("SELECT * FROM calls WHERE tenant_id = $1 AND id = $2", tenant_id, call_id)


async def list_call_messages(database: Database, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT position, role, content, spoken_at FROM call_messages
        WHERE tenant_id = $1 AND call_id = $2
        ORDER BY position
        """,
        tenant_id, call_id,
    )


async def list_tool_invocations(database: Database, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        "SELECT * FROM tool_invocations WHERE tenant_id = $1 AND call_id = $2 ORDER BY started_at",
        tenant_id, call_id,
    )


async def list_usage_records(database: Database, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        "SELECT * FROM usage_records WHERE tenant_id = $1 AND call_id = $2 ORDER BY recorded_at",
        tenant_id, call_id,
    )


async def list_audit_entries(database: Database, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT event_id, event_type, source_service, correlation_id, payload, occurred_at, recorded_at
        FROM audit_log
        WHERE tenant_id = $1 AND call_id = $2
        ORDER BY occurred_at, id
        """,
        tenant_id, call_id,
    )
