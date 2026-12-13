"""
SchedulerRunner - our local "Cloud Scheduler".

Every few seconds it looks at the cron table (jobs/registry.py) and runs each
job that is due. A job can also be started by hand: POST /jobs/{name}/run.

"Never two runs of the same job at once" - even with 2 scheduler replicas:
    Before running a job we take a Postgres ADVISORY LOCK named after the job
    (`pg_try_advisory_lock(hashtext('scheduler:<name>'))`). It is a lock that
    only exists while our database session holds it. The other replica's
    `pg_try_...` returns false immediately and it skips the job. Under the
    lock we check `scheduled_job_runs` again, so the second replica does not
    re-run a job the first one finished a second ago.

The lock is held on ONE dedicated pool connection for the whole run and is
released on that same connection (session locks belong to a connection).
If the process dies, Postgres drops the session and the lock with it.

Jobs run one after another (not in parallel) on purpose: simpler, and it
keeps the database pool small. Every job is short, and HTTP jobs time out.
"""

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter

from shared.config import Settings
from shared.database.connection import Database
from shared.events.event_bus import EventBus
from shared.telemetry import get_logger, get_tracer

from services.scheduler import repository
from services.scheduler.jobs.base import JobContext, ScheduledJob
from services.scheduler.jobs.registry import build_job_registry
from services.scheduler.metrics import SCHEDULER_JOB_DURATION_SECONDS, SCHEDULER_JOB_RUNS
from services.scheduler.routes import build_scheduler_router
from services.scheduler.timing_rules import advisory_lock_key, is_job_due

logger = get_logger(__name__)
tracer = get_tracer(__name__)

TICK_SECONDS = 5.0

# Possible results of one attempt to run a job
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_ALREADY_RUNNING = "already_running"  # another run (maybe on another replica) holds the lock
STATUS_NOT_DUE = "not_due"  # another replica ran it a moment ago


@dataclass
class JobRunResult:
    """Describe one attempted job run for logs and the internal HTTP API."""

    job_name: str
    status: str
    run_id: int | None = None
    triggered_by: str = "timer"
    duration_seconds: float = 0.0
    details: dict = field(default_factory=dict)


class SchedulerRunner:
    """Run registered jobs under database locks, whether triggered by a timer or HTTP."""

    def __init__(
        self,
        database: Database,
        settings: Settings,
        jobs: dict[str, ScheduledJob],
        event_bus: EventBus | None = None,
    ):
        self.database = database
        self.settings = settings
        self.jobs = jobs
        self.http_client = httpx.AsyncClient()
        self.context = JobContext(
            database=database, settings=settings, http_client=self.http_client, event_bus=event_bus
        )
        self.stop_requested = asyncio.Event()
        # Set by create_scheduler(): POST /jobs/{name}/run + GET /jobs (served by run_worker on port 8080)
        self.http_router: APIRouter | None = None

    # ------------------------------------------------------------------
    # Timer loop (worker interface: run_forever + stop)
    # ------------------------------------------------------------------
    async def run_forever(self) -> None:
        logger.info("scheduler started", extra={"jobs": list(self.jobs.keys())})
        try:
            while not self.stop_requested.is_set():
                try:
                    await self.run_due_jobs()
                except Exception:
                    # One bad tick (e.g. DB restart) must not kill the scheduler.
                    logger.exception("scheduler tick failed, will try again")
                await self.sleep(TICK_SECONDS)
        finally:
            await self.http_client.aclose()
            logger.info("scheduler stopped")

    def stop(self) -> None:
        self.stop_requested.set()

    async def sleep(self, seconds: float) -> None:
        """Sleep, but wake up immediately when stop() is called."""
        try:
            await asyncio.wait_for(self.stop_requested.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def run_due_jobs(self) -> None:
        last_started_by_job = await repository.fetch_last_started_at_for_all_jobs(self.database)
        now = datetime.now(timezone.utc)
        for job in self.jobs.values():
            if self.stop_requested.is_set():
                return
            if is_job_due(last_started_by_job.get(job.name), job.interval_seconds, now):
                await self.run_job(job, triggered_by="timer")

    async def latest_job_runs(self) -> dict:
        """Load run history for the read-only jobs endpoint."""
        return await repository.fetch_latest_run_per_job(self.database)

    # ------------------------------------------------------------------
    # One run (used by the timer AND by POST /jobs/{name}/run)
    # ------------------------------------------------------------------
    async def run_job(self, job: ScheduledJob, triggered_by: str) -> JobRunResult:
        lock_key = advisory_lock_key(job.name)
        async with self.database.pool.acquire() as lock_connection:
            got_lock = await repository.try_acquire_job_lock(lock_connection, lock_key)
            if not got_lock:
                SCHEDULER_JOB_RUNS.labels(job.name, STATUS_ALREADY_RUNNING).inc()
                logger.info("job already running elsewhere, skipping", extra={"job_name": job.name})
                return JobRunResult(
                    job_name=job.name, status=STATUS_ALREADY_RUNNING, triggered_by=triggered_by
                )

            try:
                if triggered_by == "timer":
                    last_started_at = await repository.fetch_last_started_at(lock_connection, job.name)
                    if not is_job_due(last_started_at, job.interval_seconds, datetime.now(timezone.utc)):
                        return JobRunResult(
                            job_name=job.name, status=STATUS_NOT_DUE, triggered_by=triggered_by
                        )

                return await self._run_while_locked(lock_connection, job, triggered_by)
            finally:
                await repository.release_job_lock(lock_connection, lock_key)

    async def _run_while_locked(self, lock_connection, job: ScheduledJob, triggered_by: str) -> JobRunResult:
        run_id = await repository.insert_job_run(lock_connection, job.name, triggered_by)
        started = time.perf_counter()

        with tracer.start_as_current_span(f"scheduler.job {job.name}") as span:
            span.set_attribute("scheduler.job_name", job.name)
            span.set_attribute("scheduler.triggered_by", triggered_by)
            try:
                details = await job.run(self.context)
                status = STATUS_SUCCEEDED
            except Exception as error:  # noqa: BLE001 - a failed job is recorded, never crashes the loop
                span.record_exception(error)
                details = {"error": f"{type(error).__name__}: {error}"[:1000]}
                status = STATUS_FAILED
                logger.exception("scheduler job failed", extra={"job_name": job.name, "run_id": run_id})

        duration_seconds = time.perf_counter() - started
        await repository.finish_job_run(lock_connection, run_id, status, details)

        SCHEDULER_JOB_RUNS.labels(job.name, status).inc()
        SCHEDULER_JOB_DURATION_SECONDS.labels(job.name).observe(duration_seconds)
        logger.info(
            "scheduler job finished",
            extra={
                "job_name": job.name,
                "status": status,
                "triggered_by": triggered_by,
                "duration_seconds": round(duration_seconds, 3),
            },
        )
        return JobRunResult(
            job_name=job.name,
            status=status,
            run_id=run_id,
            triggered_by=triggered_by,
            duration_seconds=duration_seconds,
            details=details,
        )


def create_scheduler(database: Database, event_bus: EventBus, settings: Settings) -> SchedulerRunner:
    """
    FACTORY used by main.py. Jobs still only WRITE events through the outbox; the
    event bus is passed in for the stream maintenance jobs (trim + lag gauges).
    """
    runner = SchedulerRunner(database, settings, build_job_registry(settings), event_bus=event_bus)
    runner.http_router = build_scheduler_router(runner)
    return runner
