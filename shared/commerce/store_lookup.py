"""
SQL lookups that connect OUR data to the commerce store.

Why this matters for security: the store id is always read from
`tenant_integrations` for the tenant of the call. It is never taken from the
tool arguments, so a caller cannot trick the agent into reading another
tenant's store ("look up order 5 in globex-store").

Both functions accept either a `Database` or an `asyncpg.Connection`
(both have `fetchval`), so they work inside and outside a transaction.
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database

COMMERCE_PROVIDER_NAME = "commerce"


async def find_store_id_for_tenant(
    connection_or_database: Database | asyncpg.Connection, tenant_id: UUID
) -> str | None:
    """The tenant's commerce store id (e.g. 'acme-store'), or None if the tenant has no store connected."""
    return await connection_or_database.fetchval(
        """
        SELECT external_account_id
        FROM tenant_integrations
        WHERE tenant_id = $1 AND provider = $2
        ORDER BY created_at
        LIMIT 1
        """,
        tenant_id,
        COMMERCE_PROVIDER_NAME,
    )


async def find_customer_phone(
    connection_or_database: Database | asyncpg.Connection, tenant_id: UUID, customer_id: UUID
) -> str | None:
    """Phone number of one of OUR customers - only if that customer belongs to this tenant."""
    return await connection_or_database.fetchval(
        "SELECT phone_number FROM customers WHERE id = $1 AND tenant_id = $2",
        customer_id,
        tenant_id,
    )
