"""Tenant endpoints for campaigns (create, list, details with call job statuses)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.campaigns import repository
from services.api_service.campaigns.schemas import CampaignCreate, CampaignDetail, CampaignOut
from services.api_service.campaigns.service import (
    CampaignAgentConfigNotFoundError,
    CampaignCustomerNotFoundError,
    CampaignService,
    EmptyAudienceError,
)
from services.api_service.dependencies import (
    TenantContext,
    get_database,
    get_settings_from_app,
    require_tenant,
    require_writer,
)
from shared.config import Settings
from shared.database.connection import Database

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


@router.post("", response_model=CampaignOut, status_code=201)
async def create_campaign(
    body: CampaignCreate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_settings_from_app),
):
    service = CampaignService(database, settings.service_name)
    try:
        return await service.create_campaign(tenant.tenant_id, body)
    except CampaignCustomerNotFoundError:
        raise HTTPException(status_code=404, detail="Customer not found")
    except CampaignAgentConfigNotFoundError:
        raise HTTPException(status_code=404, detail="Agent config not found")
    except EmptyAudienceError:
        raise HTTPException(status_code=422, detail="The campaign has no customers to call")


@router.get("", response_model=list[CampaignOut])
async def list_campaigns(
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    rows = await repository.list_campaigns(database, tenant.tenant_id, limit)
    return [dict(row) for row in rows]


@router.get("/{campaign_id}", response_model=CampaignDetail)
async def get_campaign(
    campaign_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    campaign = await repository.get_campaign(database, tenant.tenant_id, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    audience = await repository.list_audience(database, tenant.tenant_id, campaign_id)
    return {**dict(campaign), "audience": [dict(row) for row in audience]}
