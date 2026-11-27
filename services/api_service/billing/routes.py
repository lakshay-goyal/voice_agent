"""
Tenant endpoints to look at invoices and payments (read only).

Invoices and payments are written by the billing worker and the payment
webhook; the API only shows them. The tenant comes from require_tenant
(API key lookup), so a tenant can only ever see its own invoices.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.billing import repository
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
