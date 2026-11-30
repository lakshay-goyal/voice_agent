"""
SQL for billing: invoices, billing line items and payments. SQL only, no logic.

Every query filters by tenant_id. The only exceptions are the two "find work"
queries used by the platform jobs (close period / reconcile payments); they
return (tenant_id, id) pairs and every later query is tenant-scoped again.
"""

from datetime import datetime
from decimal import Decimal

import asyncpg

from shared.database.connection import Database

from services.billing.invoice_totals import InvoiceTotals

# Most functions work with a plain Database (one query) or a Connection (inside a transaction).
QueryRunner = Database | asyncpg.Connection


# ---------------------------------------------------------------------
# Line items + open invoices (billing consumer)
# ---------------------------------------------------------------------
async def line_item_exists(connection: asyncpg.Connection, tenant_id: str, source_key: str) -> bool:
    found = await connection.fetchval(
        "SELECT 1 FROM billing_line_items WHERE tenant_id = $1 AND source_key = $2",
        tenant_id,
        source_key,
    )
    return found is not None


async def add_amount_to_open_invoice(
    connection: asyncpg.Connection,
    tenant_id: str,
    period_start: datetime,
    period_end: datetime,
    currency: str,
    amount: Decimal,
) -> asyncpg.Record:
    """
    Create the tenant's OPEN invoice for the period, or add to it if it exists.

    The partial unique index (one OPEN invoice per tenant + period) makes this
    one atomic statement, and it locks the invoice row until our transaction
    commits, so the period closer cannot finalize it halfway through.

    Returns the invoice AFTER the change (the new subtotal goes into the
    billing.usage.accrued event).
    """
    return await connection.fetchrow(
        """
        INSERT INTO invoices (tenant_id, period_start, period_end, currency, subtotal, line_count)
        VALUES ($1, $2, $3, $4, $5, 1)
        ON CONFLICT (tenant_id, period_start) WHERE status = 'open'
        DO UPDATE SET subtotal   = invoices.subtotal + EXCLUDED.subtotal,
                      line_count = invoices.line_count + 1,
                      updated_at = now()
        RETURNING id, currency, subtotal, period_start, period_end
        """,
        tenant_id,
        period_start,
        period_end,
        currency,
        amount,
    )


async def insert_line_item(
    connection: asyncpg.Connection,
    tenant_id: str,
    invoice_id,
    usage_record_id: int | None,
    source_key: str,
    usage_type: str,
    quantity: Decimal,
    unit: str | None,
    unit_cost: Decimal,
    amount: Decimal,
    currency: str,
    rate_card_id: str | None,
    call_id: str | None,
    usage_event_id: str,
    occurred_at: datetime,
):
    """Returns the new line id, or None if this usage (source_key) is already billed."""
    return await connection.fetchval(
        """
        INSERT INTO billing_line_items
            (tenant_id, invoice_id, usage_record_id, source_key, usage_type, quantity, unit,
             unit_cost, amount, currency, rate_card_id, call_id, usage_event_id, occurred_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
        ON CONFLICT (tenant_id, source_key) DO NOTHING
        RETURNING id
        """,
        tenant_id,
        invoice_id,
        usage_record_id,
        source_key,
        usage_type,
        quantity,
        unit,
        unit_cost,
        amount,
        currency,
        rate_card_id,
        call_id,
        usage_event_id,
        occurred_at,
    )


# ---------------------------------------------------------------------
# Closing invoices
# ---------------------------------------------------------------------
async def list_invoices_ready_to_close(
    database: Database, period_ended_before: datetime | None
) -> list[asyncpg.Record]:
    """
    Open invoices that have lines. `period_ended_before=None` means "all open
    invoices" (forced close of the current period, used by the demo).
    """
    return await database.fetch(
        """
        SELECT id, tenant_id
        FROM invoices
        WHERE status = 'open'
          AND line_count > 0
          AND ($1::timestamptz IS NULL OR period_end <= $1)
        ORDER BY period_start
        """,
        period_ended_before,
    )


async def lock_open_invoice(connection: asyncpg.Connection, tenant_id, invoice_id) -> asyncpg.Record | None:
    """Lock the invoice row so no usage line can be added while we finalize it."""
    return await connection.fetchrow(
        """
        SELECT id, tenant_id, period_start, period_end, currency
        FROM invoices
        WHERE tenant_id = $1 AND id = $2 AND status = 'open'
        FOR UPDATE
        """,
        tenant_id,
        invoice_id,
    )


async def list_line_amounts(connection: asyncpg.Connection, tenant_id, invoice_id) -> list[Decimal]:
    rows = await connection.fetch(
        "SELECT amount FROM billing_line_items WHERE tenant_id = $1 AND invoice_id = $2",
        tenant_id,
        invoice_id,
    )
    return [row["amount"] for row in rows]


async def finalize_invoice(
    connection: asyncpg.Connection, tenant_id, invoice_id, totals: InvoiceTotals, new_status: str
) -> None:
    """Freeze the invoice with totals recomputed from its lines (not the running subtotal)."""
    await connection.execute(
        """
        UPDATE invoices
        SET status = $3, subtotal = $4, total_amount = $5, line_count = $6,
            finalized_at = now(), updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        invoice_id,
        new_status,
        totals.subtotal,
        totals.total_amount,
        totals.line_count,
    )


async def set_invoice_status(connection: asyncpg.Connection, tenant_id, invoice_id, new_status: str) -> None:
    await connection.execute(
        "UPDATE invoices SET status = $3, updated_at = now() WHERE tenant_id = $1 AND id = $2",
        tenant_id,
        invoice_id,
        new_status,
    )


# ---------------------------------------------------------------------
# Payments
# ---------------------------------------------------------------------
async def insert_payment(
    connection: asyncpg.Connection,
    tenant_id,
    invoice_id,
    amount: Decimal,
    currency: str,
    idempotency_key: str,
):
    """Returns the new payment id, or None if a payment with this idempotency key already exists."""
    return await connection.fetchval(
        """
        INSERT INTO payments (tenant_id, invoice_id, amount, currency, status, idempotency_key)
        VALUES ($1, $2, $3, $4, 'pending', $5)
        ON CONFLICT (idempotency_key) DO NOTHING
        RETURNING id
        """,
        tenant_id,
        invoice_id,
        amount,
        currency,
        idempotency_key,
    )


async def get_payment_account_id(database: QueryRunner, tenant_id) -> str | None:
    """The tenant's account at the payment provider (trusted data from tenant_integrations)."""
    return await database.fetchval(
        """
        SELECT external_account_id FROM tenant_integrations
        WHERE tenant_id = $1 AND provider = 'payment'
        ORDER BY created_at
        LIMIT 1
        """,
        tenant_id,
    )


async def record_payment_attempt(database: QueryRunner, tenant_id, payment_id) -> None:
    """Count the attempt; updated_at also spaces out reconcile retries."""
    await database.execute(
        "UPDATE payments SET attempt_count = attempt_count + 1, updated_at = now() WHERE tenant_id = $1 AND id = $2",
        tenant_id,
        payment_id,
    )


async def set_provider_payment_id(
    database: QueryRunner, tenant_id, payment_id, provider_payment_id: str | None
) -> None:
    await database.execute(
        """
        UPDATE payments SET provider_payment_id = COALESCE($3, provider_payment_id), updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        payment_id,
        provider_payment_id,
    )


async def list_stale_pending_payments(
    database: Database, older_than_seconds: int, limit: int
) -> list[asyncpg.Record]:
    """Pending payments nobody touched for a while (we never learned the provider's answer)."""
    return await database.fetch(
        """
        SELECT id, tenant_id, invoice_id, amount, currency, idempotency_key
        FROM payments
        WHERE status = 'pending'
          AND updated_at < now() - make_interval(secs => $1)
        ORDER BY created_at
        LIMIT $2
        """,
        older_than_seconds,
        limit,
    )


async def lock_payment(connection: asyncpg.Connection, tenant_id, payment_id) -> asyncpg.Record | None:
    return await connection.fetchrow(
        """
        SELECT id, tenant_id, invoice_id, amount, currency, status, provider_payment_id
        FROM payments
        WHERE tenant_id = $1 AND id = $2
        FOR UPDATE
        """,
        tenant_id,
        payment_id,
    )


async def find_payment_id_by_provider_id(connection: asyncpg.Connection, tenant_id, provider_payment_id: str):
    return await connection.fetchval(
        "SELECT id FROM payments WHERE tenant_id = $1 AND provider_payment_id = $2",
        tenant_id,
        provider_payment_id,
    )


async def update_payment_result(
    connection: asyncpg.Connection,
    tenant_id,
    payment_id,
    new_status: str,
    provider_payment_id: str | None,
    error: str | None,
) -> None:
    await connection.execute(
        """
        UPDATE payments
        SET status = $3, provider_payment_id = COALESCE($4, provider_payment_id), error = $5, updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        payment_id,
        new_status,
        provider_payment_id,
        error,
    )
