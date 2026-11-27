"""
Tenant endpoints for call jobs.

Before scheduling we check that the customer (and the agent config, if one
is given) belong to the CALLING tenant. Otherwise a tenant could make our
platform call another tenant's customer.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.agent_configs import repository as agent_configs_repository
from services.api_service.call_jobs import repository
from services.api_service.call_jobs.schemas import CallJobCreate, CallJobOut
from services.api_service.call_jobs.service import CallJobRequest, schedule_call_job
from services.api_service.customers import repository as customers_repository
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
    # Check references first so the caller gets a clear 404 instead of a database error.
    if await customers_repository.get_tenant_customer(database, tenant.tenant_id, body.customer_id) is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    if body.agent_config_id is not None:
        config = await agent_configs_repository.get_agent_config(database, tenant.tenant_id, body.agent_config_id)
        if config is None:
            raise HTTPException(status_code=404, detail="Agent config not found")

    request = CallJobRequest(
        tenant_id=str(tenant.tenant_id),
        customer_id=body.customer_id,
        agent_config_id=body.agent_config_id,
        reason=body.reason,
        scheduled_at=body.scheduled_at,
        idempotency_key=body.idempotency_key,
        source_service=settings.service_name,
    )
    async with database.transaction() as connection:
        job = await schedule_call_job(connection, request)
    return dict(job)


@router.get("", response_model=list[CallJobOut])
async def list_call_jobs(
    status: str | None = None,
    campaign_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    rows = await repository.list_call_jobs(database, tenant.tenant_id, status, limit, campaign_id)
    return [dict(row) for row in rows]
