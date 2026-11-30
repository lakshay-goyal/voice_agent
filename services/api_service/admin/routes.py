"""
Admin endpoints.

  - Tenant scoped (X-Api-Key): support tickets, notifications, usage summary.
  - Platform only (X-Admin-Key): dead letters (list + replay), because a dead
    letter can belong to any tenant (or to none, if it was too broken to parse).
"""

from fastapi import APIRouter, Depends, HTTPException, Query

from services.api_service.admin import service
from services.api_service.admin.service import (
    DeadLetterNotFoundError,
    InvalidDeadLetterEnvelopeError,
    OutboxRowMissingError,
    replay_dead_letter,
)
from services.api_service.dependencies import (
    TenantContext,
    get_database,
    get_event_bus,
    require_platform_admin,
    require_tenant,
)
from shared.database.connection import Database
from shared.events import EventBus

router = APIRouter(prefix="/api", tags=["admin"])


@router.get("/tickets")
async def list_tickets(
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await service.list_tickets(database, tenant.tenant_id, status, limit)


@router.get("/notifications")
async def list_notifications(
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await service.list_notifications(database, tenant.tenant_id, status, limit)


@router.get("/usage/summary")
async def usage_summary(
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    return await service.usage_summary(database, tenant.tenant_id)


@router.get("/dead-letters", dependencies=[Depends(require_platform_admin)])
async def list_dead_letters(
    only_open: bool = Query(default=False, description="true = hide already replayed events"),
    limit: int = Query(default=50, ge=1, le=500),
    database: Database = Depends(get_database),
):
    return await service.list_dead_letters(database, only_open, limit)


@router.post("/dead-letters/{dead_letter_id}/replay", dependencies=[Depends(require_platform_admin)])
async def replay(
    dead_letter_id: int,
    database: Database = Depends(get_database),
    event_bus: EventBus = Depends(get_event_bus),
):
    try:
        return await replay_dead_letter(database, event_bus, dead_letter_id)
    except DeadLetterNotFoundError:
        raise HTTPException(status_code=404, detail="Dead letter not found")
    except InvalidDeadLetterEnvelopeError:
        raise HTTPException(
            status_code=422, detail="The stored event envelope is invalid and cannot be replayed"
        )
    except OutboxRowMissingError:
        raise HTTPException(status_code=409, detail="The outbox row is gone or already published")
