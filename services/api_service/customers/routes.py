"""
Tenant endpoints for customers.

The tenant always comes from `require_tenant` (the API key), never from the
request body. A customer of another tenant answers 404, exactly like a
customer that does not exist, so callers cannot even learn that it exists.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.customers import service
from services.api_service.customers.schemas import (
    ConsentUpdate,
    CustomerCreate,
    CustomerOut,
    MemoryCreate,
    MemoryOut,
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

router = APIRouter(prefix="/api/customers", tags=["customers"])


@router.post("", response_model=CustomerOut, status_code=201)
async def create_customer(
    body: CustomerCreate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
):
    try:
        return await service.create_customer(database, tenant.tenant_id, body)
    except service.CustomerAlreadyExistsError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("", response_model=list[CustomerOut])
async def list_customers(
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await service.list_customers(database, tenant.tenant_id, limit)


@router.get("/{customer_id}", response_model=CustomerOut)
async def get_customer(
    customer_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    try:
        return await service.get_customer(database, tenant.tenant_id, customer_id)
    except service.CustomerNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.patch("/{customer_id}/consent", response_model=CustomerOut)
async def update_consent(
    customer_id: UUID,
    body: ConsentUpdate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
):
    """Record "do not call me" / consent changes. The dispatcher checks these before every dial."""
    try:
        return await service.update_consent(database, tenant.tenant_id, customer_id, body)
    except service.CustomerNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/{customer_id}/calls")
async def list_customer_calls(
    customer_id: UUID,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    try:
        return await service.list_customer_calls(database, tenant.tenant_id, customer_id, limit)
    except service.CustomerNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/{customer_id}/memories", response_model=list[MemoryOut])
async def list_customer_memories(
    customer_id: UUID,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    """What the voice agent remembers about this customer, newest first."""
    try:
        return await service.list_memories(database, tenant.tenant_id, customer_id, limit)
    except service.CustomerNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/{customer_id}/memories", response_model=MemoryOut, status_code=201)
async def add_customer_note(
    customer_id: UUID,
    body: MemoryCreate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_settings_from_app),
):
    try:
        return await service.add_note(database, settings, tenant.tenant_id, customer_id, body.content)
    except service.CustomerNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.delete("/{customer_id}/memories/{memory_id}", status_code=204)
async def delete_customer_memory(
    customer_id: UUID,
    memory_id: UUID,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
) -> None:
    try:
        await service.delete_memory(database, tenant.tenant_id, customer_id, memory_id)
    except service.MemoryNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
