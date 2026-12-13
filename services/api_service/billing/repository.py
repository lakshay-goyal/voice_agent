"""SQL to READ invoices, their lines, payments and the usage ledger. Every query is scoped to one tenant."""

from datetime import datetime
from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def list_invoices(
    database: Database, tenant_id: UUID, status: str | None, limit: int
) -> list[asyncpg.Record]:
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
        tenant_id,
        status,
        limit,
    )


async def get_invoice(database: Database, tenant_id: UUID, invoice_id: UUID) -> asyncpg.Record | None:
    return await database.fetchrow(
        """
        SELECT id, period_start, period_end, status, subtotal, total_amount, line_count, currency,
               created_at, updated_at, finalized_at
        FROM invoices
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        invoice_id,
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
        tenant_id,
        invoice_id,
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
        tenant_id,
        invoice_id,
        status,
        limit,
    )


async def list_usage_records(
    database: Database, tenant_id: UUID, usage_type: str | None, call_id: UUID | None, limit: int
) -> list[asyncpg.Record]:
    """The rated usage ledger, newest first (what usage metering recorded)."""
    return await database.fetch(
        """
        SELECT id, call_id, source_key, usage_type, quantity, unit, unit_cost, total_cost, currency,
               rate_card_id, recorded_at
        FROM usage_records
        WHERE tenant_id = $1
          AND ($2::text IS NULL OR usage_type = $2)
          AND ($3::uuid IS NULL OR call_id = $3)
        ORDER BY recorded_at DESC, id DESC
        LIMIT $4
        """,
        tenant_id,
        usage_type,
        call_id,
        limit,
    )


async def summarize_usage_between(
    database: Database, tenant_id: UUID, period_start: datetime, period_end: datetime
) -> list[asyncpg.Record]:
    """Usage per type (and currency) recorded inside one billing period. `period_end` is exclusive."""
    return await database.fetch(
        """
        SELECT usage_type,
               currency,
               COUNT(*)        AS records,
               SUM(quantity)   AS total_quantity,
               SUM(total_cost) AS total_cost
        FROM usage_records
        WHERE tenant_id = $1
          AND recorded_at >= $2
          AND recorded_at < $3
        GROUP BY usage_type, currency
        ORDER BY usage_type, currency
        """,
        tenant_id,
        period_start,
        period_end,
    )
