"""Platform-admin endpoints to create tenants and give them API keys (header X-Admin-Key)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from services.api_service.dependencies import get_database, require_platform_admin
from services.api_service.tenants import service
from services.api_service.tenants.schemas import ApiKeyCreate, ApiKeyCreated, TenantCreate, TenantOut
from services.api_service.tenants.service import DuplicateTenantSlugError, TenantNotFoundError, create_api_key
from shared.database.connection import Database

router = APIRouter(prefix="/api/tenants", tags=["tenants"], dependencies=[Depends(require_platform_admin)])


@router.post("", response_model=TenantOut, status_code=201)
async def create_tenant(body: TenantCreate, database: Database = Depends(get_database)):
    try:
        return await service.create_tenant(database, body)
    except DuplicateTenantSlugError:
        raise HTTPException(status_code=409, detail="A tenant with this slug already exists")


@router.get("", response_model=list[TenantOut])
async def list_tenants(database: Database = Depends(get_database)):
    return await service.list_tenants(database)


@router.post("/{tenant_id}/api-keys", response_model=ApiKeyCreated, status_code=201)
async def create_tenant_api_key(
    tenant_id: UUID, body: ApiKeyCreate, database: Database = Depends(get_database)
):
    try:
        return await create_api_key(database, tenant_id, body.label)
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail="Tenant not found")
