"""
SQL for the company context: one tenant's policies and one caller's recent memories.

Both functions accept a `Database` or an `asyncpg.Connection` (both have `fetch`),
like shared/commerce/store_lookup.py, and always filter by tenant.
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database

MAX_POLICIES = 50


async def list_policies(
    connection_or_database: Database | asyncpg.Connection, tenant_id: UUID, max_content_chars: int
) -> list[asyncpg.Record]:
    """The tenant's policy articles; the content is cut because a longer one never fits the prompt anyway."""
    return await connection_or_database.fetch(
        """
        SELECT title, left(content, $2) AS content
        FROM knowledge_articles
        WHERE tenant_id = $1 AND category = 'policy'
        ORDER BY title, id
        LIMIT $3
        """,
        tenant_id,
        max_content_chars,
        MAX_POLICIES,
    )


async def list_recent_memories(
    connection_or_database: Database | asyncpg.Connection, tenant_id: UUID, customer_id: UUID, limit: int
) -> list[asyncpg.Record]:
    """
    Newest memories of one customer of this tenant.

    A tenant that switched off the get_customer_memory tool does not want memory used in
    calls, so the prompt follows the same switch.
    """
    return await connection_or_database.fetch(
        """
        SELECT kind, content, occurred_at
        FROM customer_memories
        WHERE tenant_id = $1 AND customer_id = $2
          AND EXISTS (
              SELECT 1 FROM tenant_tool_permissions
              WHERE tenant_id = $1 AND tool_name = 'get_customer_memory' AND allowed
          )
        ORDER BY occurred_at DESC, id
        LIMIT $3
        """,
        tenant_id,
        customer_id,
        limit,
    )
