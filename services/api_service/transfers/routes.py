"""
Tenant-scoped endpoints for human transfer.

  GET  /api/transfer-destinations      -> the tenant's approved numbers
  POST /api/transfer-destinations      -> approve a new number (optionally the default)
  GET  /api/calls/{call_id}/transfers  -> transfers that happened in one call

Routes stay thin: the tenant comes from `require_tenant` (API key lookup), SQL is in repository.py.
"""

from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException

from services.api_service.dependencies import TenantContext, get_database, require_tenant, require_writer
from services.api_service.transfers import repository
from services.api_service.transfers.schemas import CallTransferOut, TransferDestinationCreate, TransferDestinationOut
from shared.database.connection import Database
from shared.telemetry import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["transfers"])


@router.get("/transfer-destinations", response_model=list[TransferDestinationOut])
async def list_transfer_destinations(
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    rows = await repository.list_destinations(database, tenant.tenant_id)
    return [dict(row) for row in rows]


@router.post("/transfer-destinations", response_model=TransferDestinationOut, status_code=201)
async def create_transfer_destination(
    body: TransferDestinationCreate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
):
    try:
        async with database.transaction() as conn:
            if body.is_default:
                await repository.clear_default_destination(conn, tenant.tenant_id)
            row = await repository.insert_destination(conn, tenant.tenant_id, body.name, body.phone_number, body.is_default)
    except asyncpg.UniqueViolationError:
        raise HTTPException(status_code=409, detail="This number is already an approved destination")
    logger.info("Transfer destination approved", extra={"tenant_id": str(tenant.tenant_id), "destination_id": str(row["id"])})
    return dict(row)


@router.get("/calls/{call_id}/transfers", response_model=list[CallTransferOut])
async def list_call_transfers(
    call_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    # 404 (not 403) for another tenant's call, so we do not even reveal that it exists.
    if not await repository.call_belongs_to_tenant(database, tenant.tenant_id, call_id):
        raise HTTPException(status_code=404, detail="Call not found")
    rows = await repository.list_transfers_for_call(database, tenant.tenant_id, call_id)
    return [dict(row) for row in rows]
