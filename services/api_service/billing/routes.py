"""
Tenant endpoints to look at invoices, payments and usage (read only).

    GET /api/usage            -> the rated usage ledger (voice seconds, tool calls)
    GET /api/billing/accrued  -> what the business owes so far (open invoices)
                                 and this month's usage per type

Invoices and payments are written by the billing worker and the payment
webhook; the API only shows them. The tenant comes from require_tenant
(API key lookup), so a tenant can only ever see its own invoices.
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.billing import repository
from services.api_service.billing.accrued import build_accrued_charges
from services.billing.periods import billing_period_for
from services.api_service.dependencies import TenantContext, get_database, require_tenant
from shared.database.connection import Database

router = APIRouter(prefix="/api", tags=["billing"])


@router.get("/invoices")
async def list_invoices(
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    rows = await repository.list_invoices(database, tenant.tenant_id, status, limit)
    return [dict(row) for row in rows]


@router.get("/invoices/{invoice_id}")
async def get_invoice(
    invoice_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    """One invoice with its line items and payment attempts."""
    invoice = await repository.get_invoice(database, tenant.tenant_id, invoice_id)
    if invoice is None:
        # Same answer for "does not exist" and "belongs to another tenant".
        raise HTTPException(status_code=404, detail="Invoice not found")

    lines = await repository.list_invoice_lines(database, tenant.tenant_id, invoice_id)
    payments = await repository.list_payments(database, tenant.tenant_id, invoice_id, None, 50)
    return {
        **dict(invoice),
        "lines": [dict(row) for row in lines],
        "payments": [dict(row) for row in payments],
    }


@router.get("/payments")
async def list_payments(
    status: str | None = None,
    invoice_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    rows = await repository.list_payments(database, tenant.tenant_id, invoice_id, status, limit)
    return [dict(row) for row in rows]


@router.get("/usage")
async def list_usage(
    usage_type: str | None = None,
    call_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    rows = await repository.list_usage_records(database, tenant.tenant_id, usage_type, call_id, limit)
    return [dict(row) for row in rows]


@router.get("/billing/accrued")
async def accrued_charges(
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    """
    Accrued charges = subtotal of the OPEN invoices. We use the same monthly
    UTC period as the billing worker, so both agree on "this month".
    """
    period = billing_period_for(datetime.now(timezone.utc))
    open_invoices = await repository.list_invoices(database, tenant.tenant_id, "open", 50)
    usage_rows = await repository.summarize_usage_between(database, tenant.tenant_id, period.start, period.end)
    return build_accrued_charges(period.start, period.end, open_invoices, usage_rows)
