"""
HTTP routes of the scheduler (port 8080 in the container, 8120 on the host).

    GET  /jobs                 -> the cron table + the last run of each job
    POST /jobs/{job_name}/run  -> run one job now ("Run now" button / demo script)

Both need the header `X-Internal-Token` (same INTERNAL_API_TOKEN as every
other internal route). The demo calls them from the host with the token from
.env, exactly like Cloud Scheduler would call with its service credentials.
Routes stay thin: the runner does the work.
"""

from datetime import datetime
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from shared.security.internal_auth import require_internal_token

from services.scheduler.jobs.http_job import HttpTriggerJob

if TYPE_CHECKING:
    from services.scheduler.runner import SchedulerRunner


class LastRunResponse(BaseModel):
    """Expose the timing, status, and details of a scheduled job's latest run."""

    run_id: int
    started_at: datetime
    finished_at: datetime | None
    status: str
    triggered_by: str
    details: dict


class JobSummaryResponse(BaseModel):
    """Describe a registered job's schedule and most recent execution."""

    name: str
    kind: str
    interval_seconds: int
    description: str
    last_run: LastRunResponse | None


class JobListResponse(BaseModel):
    """Return the scheduler's registered jobs through the HTTP API."""

    jobs: list[JobSummaryResponse]


class RunJobRequest(BaseModel):
    """Optional body of POST /jobs/{name}/run."""

    http_body: dict | None = None  # replaces the JSON body an HTTP job sends (one run only)


class JobRunResponse(BaseModel):
    """Return the outcome and timing of a requested scheduler job run."""

    job_name: str
    status: str  # succeeded | failed | already_running
    run_id: int | None
    triggered_by: str
    duration_seconds: float
    details: dict


def _to_last_run(row) -> LastRunResponse | None:
    if row is None:
        return None
    return LastRunResponse(
        run_id=row["id"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        status=row["status"],
        triggered_by=row["triggered_by"],
        details=row["details"] or {},
    )


def build_scheduler_router(runner: "SchedulerRunner") -> APIRouter:
    router = APIRouter(prefix="/jobs", tags=["scheduler"], dependencies=[Depends(require_internal_token)])

    @router.get("", response_model=JobListResponse)
    async def list_jobs() -> JobListResponse:
        latest_runs = await runner.latest_job_runs()
        summaries = [
            JobSummaryResponse(
                name=job.name,
                kind=job.kind,
                interval_seconds=job.interval_seconds,
                description=job.description,
                last_run=_to_last_run(latest_runs.get(job.name)),
            )
            for job in runner.jobs.values()
        ]
        return JobListResponse(jobs=summaries)

    @router.post("/{job_name}/run", response_model=JobRunResponse)
    async def run_job_now(job_name: str, run_request: RunJobRequest | None = None) -> JobRunResponse:
        job = runner.jobs.get(job_name)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown job '{job_name}'")

        # "Run now" may send a different body to an HTTP job, e.g. the demo closes the
        # CURRENT billing period with {"force_current_period": true}. The cron table
        # itself is never changed; we run a one-off copy of the job.
        if run_request is not None and run_request.http_body is not None:
            if not isinstance(job, HttpTriggerJob):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST, detail="http_body only works for HTTP jobs"
                )
            job = HttpTriggerJob(
                name=job.name,
                interval_seconds=job.interval_seconds,
                url=job.url,
                description=job.description,
                body=run_request.http_body,
            )

        result = await runner.run_job(job, triggered_by="http")
        if result.status == "already_running":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=f"Job '{job_name}' is already running"
            )

        return JobRunResponse(
            job_name=result.job_name,
            status=result.status,
            run_id=result.run_id,
            triggered_by=result.triggered_by,
            duration_seconds=round(result.duration_seconds, 3),
            details=result.details,
        )

    return router
