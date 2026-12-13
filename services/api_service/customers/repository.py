"""
SQL for the customers table (no business logic here).

Every query that an API caller can trigger is filtered by `tenant_id`, so a
tenant can only ever see its own customers.
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def insert_customer(database: Database, tenant_id: UUID, values: dict) -> asyncpg.Record:
    return await database.fetchrow(
        """
        INSERT INTO customers (tenant_id, full_name, phone_number, email, notes,
                               do_not_call, consent_status, timezone)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        RETURNING *
        """,
        tenant_id,
        values["full_name"],
        values["phone_number"],
        values["email"],
        values["notes"],
        values["do_not_call"],
        values["consent_status"],
        values["timezone"],
    )


async def list_customers(database: Database, tenant_id: UUID, limit: int) -> list[asyncpg.Record]:
    return await database.fetch(
        "SELECT * FROM customers WHERE tenant_id = $1 ORDER BY created_at DESC LIMIT $2",
        tenant_id,
        limit,
    )


async def list_customer_ids(connection, tenant_id: UUID) -> list[UUID]:
    """All customer ids of a tenant (used by "campaign for all customers")."""
    rows = await connection.fetch(
        "SELECT id FROM customers WHERE tenant_id = $1 ORDER BY created_at", tenant_id
    )
    return [row["id"] for row in rows]


async def find_existing_customer_ids(connection, tenant_id: UUID, customer_ids: list[UUID]) -> set[UUID]:
    """Which of these ids really belong to the tenant (others are unknown or another tenant's)."""
    rows = await connection.fetch(
        "SELECT id FROM customers WHERE tenant_id = $1 AND id = ANY($2::uuid[])",
        tenant_id,
        customer_ids,
    )
    return {row["id"] for row in rows}


async def get_tenant_customer(connection, tenant_id: UUID, customer_id: UUID) -> asyncpg.Record | None:
    """One customer, but only if it belongs to this tenant (otherwise None -> 404)."""
    return await connection.fetchrow(
        "SELECT * FROM customers WHERE tenant_id = $1 AND id = $2",
        tenant_id,
        customer_id,
    )


async def get_customer_by_id(database: Database, customer_id: UUID) -> asyncpg.Record | None:
    """
    NOT tenant-filtered. Only for code whose customer_id already comes from a
    trusted, tenant-checked row (e.g. the tool gateway's call context).
    API routes must use `get_tenant_customer` instead.
    """
    return await database.fetchrow("SELECT * FROM customers WHERE id = $1", customer_id)


async def update_consent(
    database: Database,
    tenant_id: UUID,
    customer_id: UUID,
    do_not_call: bool | None,
    consent_status: str | None,
) -> asyncpg.Record | None:
    # COALESCE keeps the stored value when the field was not sent (NULL).
    return await database.fetchrow(
        """
        UPDATE customers
        SET do_not_call = COALESCE($3, do_not_call),
            consent_status = COALESCE($4, consent_status)
        WHERE tenant_id = $1 AND id = $2
        RETURNING *
        """,
        tenant_id,
        customer_id,
        do_not_call,
        consent_status,
    )
