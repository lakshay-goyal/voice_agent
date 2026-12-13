"""
Tenant endpoints to look at calls (read only - calls are created by webhooks and the dispatcher).

Business dashboard (workflow step 32): every call row carries its status,
direction, customer, times, summary, intent, resolution status, tool count
and cost (`usage_cost` = voice + tools from the usage ledger).

A call of another tenant answers 404, the same as a call that does not exist.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.calls import service
from services.api_service.dependencies import TenantContext, get_database, require_tenant
from shared.database.connection import Database

router = APIRouter(prefix="/api/calls", tags=["calls"])


@router.get("")
async def list_calls(
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await service.list_calls(database, tenant.tenant_id, status, limit)


@router.get("/{call_id}")
async def get_call(
    call_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    """One call with its conversation, the tools the agent used, its stored files and what it cost."""
    try:
        return await service.get_call(database, tenant.tenant_id, call_id)
    except service.CallNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/{call_id}/timeline")
async def get_call_timeline(
    call_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    """Every domain event of this call in order (written by the audit-writer service)."""
    try:
        return await service.get_call_timeline(database, tenant.tenant_id, call_id)
    except service.CallNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
