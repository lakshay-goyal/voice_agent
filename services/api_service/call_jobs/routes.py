"""
Tenant endpoints for call jobs.

Before scheduling we check that the customer (and the agent config, if one
is given) belong to the CALLING tenant. Otherwise a tenant could make our
platform call another tenant's customer.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.call_jobs import service
from services.api_service.call_jobs.schemas import CallJobCreate, CallJobOut
from services.api_service.dependencies import (
    TenantContext,
    get_database,
    get_settings_from_app,
    require_tenant,
    require_writer,
)
from shared.config import Settings
from shared.database.connection import Database

router = APIRouter(prefix="/api/call-jobs", tags=["call-jobs"])


@router.post("", response_model=CallJobOut, status_code=201)
async def create_call_job(
    body: CallJobCreate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_settings_from_app),
):
    try:
        return await service.create_call_job(database, tenant.tenant_id, body, settings.service_name)
    except service.CallJobCustomerNotFoundError:
        raise HTTPException(status_code=404, detail="Customer not found")
    except service.CallJobAgentConfigNotFoundError:
        raise HTTPException(status_code=404, detail="Agent config not found")


@router.get("", response_model=list[CallJobOut])
async def list_call_jobs(
    status: str | None = None,
    campaign_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await service.list_call_jobs(database, tenant.tenant_id, status, limit, campaign_id)
