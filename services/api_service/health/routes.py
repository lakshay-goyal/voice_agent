"""Health checks used by Docker / Kubernetes."""

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from services.api_service.dependencies import get_database, get_event_bus
from shared.database.connection import Database
from shared.events import EventBus

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict:
    """The process is running (does not check dependencies)."""
    return {"status": "ok"}


@router.get("/ready")
async def ready(
    database: Database = Depends(get_database),
    event_bus: EventBus = Depends(get_event_bus),
):
    """The service can do real work: Postgres and Redis both answer."""
    checks = {
        "database": await database.is_healthy(),
        "redis": await event_bus.is_healthy(),
    }
    all_ok = all(checks.values())
    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={"status": "ok" if all_ok else "unavailable", "checks": checks},
    )
