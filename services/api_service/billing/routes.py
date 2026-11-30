"""
Tenant endpoints to look at invoices, payments and usage (read only).

    GET /api/usage            -> the rated usage ledger (voice seconds, tool calls)
    GET /api/billing/accrued  -> what the business owes so far (open invoices)
                                 and this month's usage per type

Invoices and payments are written by the billing worker and the payment
webhook; the API only shows them. The tenant comes from require_tenant
(API key lookup), so a tenant can only ever see its own invoices.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.billing import service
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
    return await service.list_invoices(database, tenant.tenant_id, status, limit)


@router.get("/invoices/{invoice_id}")
async def get_invoice(
    invoice_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    """One invoice with its line items and payment attempts."""
    try:
        return await service.get_invoice(database, tenant.tenant_id, invoice_id)
    except service.InvoiceNotFoundError:
        raise HTTPException(status_code=404, detail="Invoice not found")


@router.get("/payments")
async def list_payments(
    status: str | None = None,
    invoice_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await service.list_payments(database, tenant.tenant_id, invoice_id, status, limit)


@router.get("/usage")
async def list_usage(
    usage_type: str | None = None,
    call_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await service.list_usage(database, tenant.tenant_id, usage_type, call_id, limit)


@router.get("/billing/accrued")
async def accrued_charges(
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    """
    Accrued charges = subtotal of the OPEN invoices. We use the same monthly
    UTC period as the billing worker, so both agree on "this month".
    """
    return await service.accrued_charges(database, tenant.tenant_id)
