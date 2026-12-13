"""
SQL to READ calls and everything attached to a call (messages, tools, usage, audit).

Every query filters by `tenant_id`: even the child tables (messages, tools,
usage, audit) are filtered again, so a wrong call id can never leak rows of
another tenant.
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database

# One call row as the business dashboard shows it: the call itself, the
# customer's name, how many tools the agent used and what the call cost
# (voice + tools, from the usage ledger). The customer, tool and usage
# lookups are filtered by the call's tenant_id too.
CALL_OVERVIEW_SELECT = """
    SELECT c.*,
           customer.full_name AS customer_name,
           (SELECT COUNT(*) FROM tool_invocations t
             WHERE t.tenant_id = c.tenant_id AND t.call_id = c.id) AS tool_count,
           (SELECT COALESCE(SUM(u.total_cost), 0) FROM usage_records u
             WHERE u.tenant_id = c.tenant_id AND u.call_id = c.id) AS usage_cost,
           (SELECT MIN(u.currency) FROM usage_records u
             WHERE u.tenant_id = c.tenant_id AND u.call_id = c.id) AS usage_currency
    FROM calls c
    LEFT JOIN customers customer ON customer.tenant_id = c.tenant_id AND customer.id = c.customer_id
"""


async def list_calls(
    database: Database, tenant_id: UUID, status: str | None, limit: int, customer_id: UUID | None = None
) -> list[asyncpg.Record]:
    # "$2::text IS NULL OR ..." lets one query handle "filter" and "no filter".
    return await database.fetch(
        CALL_OVERVIEW_SELECT
        + """
        WHERE c.tenant_id = $1
          AND ($2::text IS NULL OR c.status = $2)
          AND ($3::uuid IS NULL OR c.customer_id = $3)
        ORDER BY c.created_at DESC
        LIMIT $4
        """,
        tenant_id,
        status,
        customer_id,
        limit,
    )


async def get_call_by_id(database: Database, tenant_id: UUID, call_id: UUID) -> asyncpg.Record | None:
    return await database.fetchrow("SELECT * FROM calls WHERE tenant_id = $1 AND id = $2", tenant_id, call_id)


async def get_call_overview(database: Database, tenant_id: UUID, call_id: UUID) -> asyncpg.Record | None:
    """Same columns as list_calls, for one call."""
    return await database.fetchrow(
        CALL_OVERVIEW_SELECT + " WHERE c.tenant_id = $1 AND c.id = $2",
        tenant_id,
        call_id,
    )


async def list_call_messages(database: Database, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT position, role, content, spoken_at FROM call_messages
        WHERE tenant_id = $1 AND call_id = $2
        ORDER BY position
        """,
        tenant_id,
        call_id,
    )


async def list_tool_invocations(database: Database, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        "SELECT * FROM tool_invocations WHERE tenant_id = $1 AND call_id = $2 ORDER BY started_at",
        tenant_id,
        call_id,
    )


async def list_usage_records(database: Database, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        "SELECT * FROM usage_records WHERE tenant_id = $1 AND call_id = $2 ORDER BY recorded_at",
        tenant_id,
        call_id,
    )


async def list_audit_entries(database: Database, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT event_id, event_type, source_service, correlation_id, payload, occurred_at, recorded_at
        FROM audit_log
        WHERE tenant_id = $1 AND call_id = $2
        ORDER BY occurred_at, id
        """,
        tenant_id,
        call_id,
    )
