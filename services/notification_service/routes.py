"""Expose authenticated notification maintenance on the worker HTTP server."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from shared.security.internal_auth import require_internal_token

from services.notification_service.stuck_sweep import StuckNotificationSweeper


class SweepResult(BaseModel):
    """Return the number of expired claims repaired by this sweep."""

    repaired: int


def build_notification_jobs_router(sweeper: StuckNotificationSweeper) -> APIRouter:
    """Wire a sweep service without putting database or delivery work in the route."""
    router = APIRouter(prefix="/jobs", dependencies=[Depends(require_internal_token)])

    @router.post("/sweep-stuck-notifications", response_model=SweepResult)
    async def sweep_stuck_notifications() -> SweepResult:
        return SweepResult(repaired=await sweeper.sweep())

    return router
