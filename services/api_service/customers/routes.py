"""
Tenant endpoints for customers.

The tenant always comes from `require_tenant` (the API key), never from the
request body. A customer of another tenant answers 404, exactly like a
customer that does not exist, so callers cannot even learn that it exists.
"""

from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.calls import repository as calls_repository
from services.api_service.customers import repository
from services.api_service.customers.schemas import ConsentUpdate, CustomerCreate, CustomerOut
from services.api_service.dependencies import TenantContext, get_database, require_tenant, require_writer
from shared.database.connection import Database
from shared.telemetry import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/customers", tags=["customers"])


@router.post("", response_model=CustomerOut, status_code=201)
async def create_customer(
    body: CustomerCreate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
):
    try:
        row = await repository.insert_customer(database, tenant.tenant_id, body.model_dump())
    except asyncpg.UniqueViolationError:
        raise HTTPException(status_code=409, detail="A customer with this phone number already exists")
    return dict(row)


@router.get("", response_model=list[CustomerOut])
async def list_customers(
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    rows = await repository.list_customers(database, tenant.tenant_id, limit)
    return [dict(row) for row in rows]


@router.get("/{customer_id}", response_model=CustomerOut)
async def get_customer(
    customer_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    row = await repository.get_tenant_customer(database, tenant.tenant_id, customer_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    return dict(row)


@router.patch("/{customer_id}/consent", response_model=CustomerOut)
async def update_consent(
    customer_id: UUID,
    body: ConsentUpdate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
):
    """Record "do not call me" / consent changes. The dispatcher checks these before every dial."""
    row = await repository.update_consent(
        database, tenant.tenant_id, customer_id, body.do_not_call, body.consent_status
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    logger.info(
        "Customer consent updated",
        extra={
            "tenant_id": str(tenant.tenant_id),
            "customer_id": str(customer_id),
            "do_not_call": row["do_not_call"],
            "consent_status": row["consent_status"],
        },
    )
    return dict(row)


@router.get("/{customer_id}/calls")
async def list_customer_calls(
    customer_id: UUID,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    if await repository.get_tenant_customer(database, tenant.tenant_id, customer_id) is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    rows = await calls_repository.list_calls(
        database, tenant.tenant_id, status=None, limit=limit, customer_id=customer_id
    )
    return [dict(row) for row in rows]
