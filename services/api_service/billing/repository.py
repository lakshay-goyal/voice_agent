"""SQL to READ invoices, their lines and payments. Every query is scoped to one tenant."""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def list_invoices(database: Database, tenant_id: UUID, status: str | None, limit: int) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT id, period_start, period_end, status, subtotal, total_amount, line_count, currency,
               created_at, updated_at, finalized_at
        FROM invoices
        WHERE tenant_id = $1
          AND ($2::text IS NULL OR status = $2)
        ORDER BY period_start DESC, created_at DESC
        LIMIT $3
        """,
        tenant_id, status, limit,
    )


async def get_invoice(database: Database, tenant_id: UUID, invoice_id: UUID) -> asyncpg.Record | None:
    return await database.fetchrow(
        """
        SELECT id, period_start, period_end, status, subtotal, total_amount, line_count, currency,
               created_at, updated_at, finalized_at
        FROM invoices
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id, invoice_id,
    )


async def list_invoice_lines(database: Database, tenant_id: UUID, invoice_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT id, source_key, usage_type, quantity, unit, unit_cost, amount, currency,
               rate_card_id, call_id, occurred_at
        FROM billing_line_items
        WHERE tenant_id = $1 AND invoice_id = $2
        ORDER BY occurred_at
        """,
        tenant_id, invoice_id,
    )


async def list_payments(
    database: Database, tenant_id: UUID, invoice_id: UUID | None, status: str | None, limit: int
) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT id, invoice_id, amount, currency, status, provider_payment_id, error,
               attempt_count, created_at, updated_at
        FROM payments
        WHERE tenant_id = $1
          AND ($2::uuid IS NULL OR invoice_id = $2)
          AND ($3::text IS NULL OR status = $3)
        ORDER BY created_at DESC
        LIMIT $4
        """,
        tenant_id, invoice_id, status, limit,
    )
