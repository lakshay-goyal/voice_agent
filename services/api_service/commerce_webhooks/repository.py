"""SQL used by commerce webhook ingress. Every query is scoped by tenant or by a trusted store mapping."""

from uuid import UUID

import asyncpg


async def find_tenant_for_store(connection: asyncpg.Connection, store_id: str) -> UUID | None:
    """
    The tenant that owns this store. This is our TRUSTED mapping: the webhook body
    only names a store, and only a store we registered maps to a tenant.
    """
    return await connection.fetchval(
        """
        SELECT tenant_id
        FROM tenant_integrations
        WHERE provider = 'commerce' AND external_account_id = $1
        """,
        store_id,
    )


async def find_customer_id_by_phone(
    connection: asyncpg.Connection, tenant_id: UUID, phone_number: str
) -> UUID | None:
    """Our customer with this phone number in THIS tenant (the same phone may exist in another tenant)."""
    return await connection.fetchval(
        "SELECT id FROM customers WHERE tenant_id = $1 AND phone_number = $2",
        tenant_id,
        phone_number,
    )
