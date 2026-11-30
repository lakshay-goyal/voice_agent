"""
Tenant-scoped endpoints for human transfer.

  GET  /api/transfer-destinations      -> the tenant's approved numbers
  POST /api/transfer-destinations      -> approve a new number (optionally the default)
  GET  /api/calls/{call_id}/transfers  -> transfers that happened in one call

Routes stay thin: the tenant comes from `require_tenant` (API key lookup), SQL is in repository.py.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from services.api_service.dependencies import TenantContext, get_database, require_tenant, require_writer
from services.api_service.transfers import service
from services.api_service.transfers.schemas import (
    CallTransferOut,
    TransferDestinationCreate,
    TransferDestinationOut,
)
from shared.database.connection import Database

router = APIRouter(prefix="/api", tags=["transfers"])


@router.get("/transfer-destinations", response_model=list[TransferDestinationOut])
async def list_transfer_destinations(
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await service.list_transfer_destinations(database, tenant.tenant_id)


@router.post("/transfer-destinations", response_model=TransferDestinationOut, status_code=201)
async def create_transfer_destination(
    body: TransferDestinationCreate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
):
    try:
        return await service.create_transfer_destination(database, tenant.tenant_id, body)
    except service.DuplicateTransferDestinationError:
        raise HTTPException(status_code=409, detail="This number is already an approved destination")


@router.get("/calls/{call_id}/transfers", response_model=list[CallTransferOut])
async def list_call_transfers(
    call_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    try:
        return await service.list_call_transfers(database, tenant.tenant_id, call_id)
    except service.TransferCallNotFoundError:
        raise HTTPException(status_code=404, detail="Call not found")
