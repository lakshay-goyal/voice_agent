"""Platform-admin endpoints to create tenants and give them API keys (header X-Admin-Key)."""

from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException

from services.api_service.dependencies import get_database, require_platform_admin
from services.api_service.tenants import repository
from services.api_service.tenants.schemas import ApiKeyCreate, ApiKeyCreated, TenantCreate, TenantOut
from services.api_service.tenants.service import TenantNotFoundError, create_api_key
from shared.database.connection import Database
from shared.telemetry import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/tenants", tags=["tenants"], dependencies=[Depends(require_platform_admin)])


@router.post("", response_model=TenantOut, status_code=201)
async def create_tenant(body: TenantCreate, database: Database = Depends(get_database)):
    try:
        row = await repository.insert_tenant(database, body.model_dump())
    except asyncpg.UniqueViolationError:
        raise HTTPException(status_code=409, detail="A tenant with this slug already exists")
    logger.info("Tenant created", extra={"tenant_id": str(row["id"]), "slug": row["slug"]})
    return dict(row)


@router.get("", response_model=list[TenantOut])
async def list_tenants(database: Database = Depends(get_database)):
    rows = await repository.list_tenants(database)
    return [dict(row) for row in rows]


@router.post("/{tenant_id}/api-keys", response_model=ApiKeyCreated, status_code=201)
async def create_tenant_api_key(tenant_id: UUID, body: ApiKeyCreate, database: Database = Depends(get_database)):
    try:
        return await create_api_key(database, tenant_id, body.label)
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail="Tenant not found")
