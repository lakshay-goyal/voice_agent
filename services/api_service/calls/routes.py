"""
Tenant endpoints to look at calls (read only - calls are created by webhooks and the dispatcher).

Business dashboard (workflow step 32): every call row carries its status,
direction, customer, times, summary, intent, resolution status, tool count
and cost (`usage_cost` = voice + tools from the usage ledger).

A call of another tenant answers 404, the same as a call that does not exist.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.artifacts import repository as artifacts_repository
from services.api_service.calls import repository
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
    rows = await repository.list_calls(database, tenant.tenant_id, status, limit)
    return [dict(row) for row in rows]


@router.get("/{call_id}")
async def get_call(
    call_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    """One call with its conversation, the tools the agent used, its stored files and what it cost."""
    call = await repository.get_call_overview(database, tenant.tenant_id, call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")

    messages = await repository.list_call_messages(database, tenant.tenant_id, call_id)
    tool_invocations = await repository.list_tool_invocations(database, tenant.tenant_id, call_id)
    artifacts = await artifacts_repository.list_call_artifacts(database, tenant.tenant_id, call_id)
    usage_records = await repository.list_usage_records(database, tenant.tenant_id, call_id)

    return {
        **dict(call),
        "messages": [dict(row) for row in messages],
        "tool_invocations": [dict(row) for row in tool_invocations],
        "artifacts": [dict(row) for row in artifacts],
        "usage": [dict(row) for row in usage_records],
    }


@router.get("/{call_id}/timeline")
async def get_call_timeline(
    call_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    """Every domain event of this call in order (written by the audit-writer service)."""
    if await repository.get_call_by_id(database, tenant.tenant_id, call_id) is None:
        raise HTTPException(status_code=404, detail="Call not found")
    rows = await repository.list_audit_entries(database, tenant.tenant_id, call_id)
    return [dict(row) for row in rows]
