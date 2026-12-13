"""
HTTP routes of the call dispatcher (served on port 8080 by run_worker).

    POST /tasks/dial-call-job      <- task queue ("Cloud Tasks") when a job is due
    POST /jobs/recover-stuck-jobs  <- scheduler ("Cloud Scheduler"), every minute
    POST /jobs/reconcile-dials     <- scheduler
    POST /jobs/reconcile-calls     <- scheduler

All of them need the header X-Internal-Token. Routes stay thin: validate the
body, call the service, turn the result into an HTTP answer.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from shared.security.internal_auth import require_internal_token
from services.call_dispatcher.dispatcher import (
    OUTCOME_NOT_CLAIMABLE,
    OUTCOME_UNCERTAIN,
    CallDispatcher,
)
from services.call_dispatcher.reconciliation import DispatchReconciler


class DialCallJobRequest(BaseModel):
    """Body the task queue sends. The tenant comes from our own event, not from an outside caller."""

    call_job_id: UUID
    tenant_id: UUID
    correlation_id: str | None = None


class RepairResult(BaseModel):
    """Return the number of records repaired by an internal dispatcher job."""

    repaired: int


def build_dispatcher_router(dispatcher: CallDispatcher, reconciler: DispatchReconciler) -> APIRouter:
    router = APIRouter(dependencies=[Depends(require_internal_token)])

    @router.post("/tasks/dial-call-job")
    async def dial_call_job(request: DialCallJobRequest) -> JSONResponse:
        result = await dispatcher.dial_call_job(
            str(request.call_job_id), str(request.tenant_id), request.correlation_id
        )

        if result.outcome == OUTCOME_NOT_CLAIMABLE:
            # 409 tells the task queue "don't retry": the job was already handled
            # (duplicate delivery), is not due yet, or no longer exists.
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="call job is not claimable")

        # 202 = we could not confirm the dial; reconcile-dials will settle it.
        status_code = status.HTTP_202_ACCEPTED if result.outcome == OUTCOME_UNCERTAIN else status.HTTP_200_OK
        return JSONResponse(
            status_code=status_code,
            content={"outcome": result.outcome, "call_id": result.call_id, "detail": result.detail},
        )

    @router.post("/jobs/recover-stuck-jobs", response_model=RepairResult)
    async def recover_stuck_jobs() -> RepairResult:
        return RepairResult(repaired=await reconciler.recover_stuck_jobs())

    @router.post("/jobs/reconcile-dials", response_model=RepairResult)
    async def reconcile_dials() -> RepairResult:
        return RepairResult(repaired=await reconciler.reconcile_dials())

    @router.post("/jobs/reconcile-calls", response_model=RepairResult)
    async def reconcile_calls() -> RepairResult:
        return RepairResult(repaired=await reconciler.reconcile_calls())

    return router
