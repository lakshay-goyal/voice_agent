"""Build tenant billing views using the same UTC periods as the billing worker."""

from datetime import datetime, timezone
from uuid import UUID

from services.api_service.billing import repository
from services.api_service.billing.accrued import build_accrued_charges
from services.billing.periods import billing_period_for
from shared.database.connection import Database


class InvoiceNotFoundError(Exception):
    """The invoice is missing or belongs to another tenant."""


async def list_invoices(database: Database, tenant_id: UUID, status: str | None, limit: int) -> list[dict]:
    rows = await repository.list_invoices(database, tenant_id, status, limit)
    return [dict(row) for row in rows]


async def get_invoice(database: Database, tenant_id: UUID, invoice_id: UUID) -> dict:
    invoice = await repository.get_invoice(database, tenant_id, invoice_id)
    if invoice is None:
        raise InvoiceNotFoundError()
    lines = await repository.list_invoice_lines(database, tenant_id, invoice_id)
    payments = await repository.list_payments(database, tenant_id, invoice_id, None, 50)
    return {
        **dict(invoice),
        "lines": [dict(row) for row in lines],
        "payments": [dict(row) for row in payments],
    }


async def list_payments(
    database: Database, tenant_id: UUID, invoice_id: UUID | None, status: str | None, limit: int
) -> list[dict]:
    rows = await repository.list_payments(database, tenant_id, invoice_id, status, limit)
    return [dict(row) for row in rows]


async def list_usage(
    database: Database, tenant_id: UUID, usage_type: str | None, call_id: UUID | None, limit: int
) -> list[dict]:
    rows = await repository.list_usage_records(database, tenant_id, usage_type, call_id, limit)
    return [dict(row) for row in rows]


async def accrued_charges(database: Database, tenant_id: UUID) -> dict:
    period = billing_period_for(datetime.now(timezone.utc))
    open_invoices = await repository.list_invoices(database, tenant_id, "open", 50)
    usage_rows = await repository.summarize_usage_between(database, tenant_id, period.start, period.end)
    return build_accrued_charges(period.start, period.end, open_invoices, usage_rows)
