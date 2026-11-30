"""
ScheduledJob - the interface every scheduler job implements.

A job only says:
    name              -> "sweep_stuck_tools" (also the URL: POST /jobs/sweep_stuck_tools/run)
    interval_seconds  -> how often the timer runs it
    run(context)      -> do the work once and return a small dict of details

Everything else (timer, "never run twice at once" lock, run history in
`scheduled_job_runs`, metrics, the HTTP trigger) is done ONCE by
`runner.py::SchedulerRunner`, so each job file stays small.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

from shared.config import Settings
from shared.database.connection import Database
from shared.events.event_bus import EventBus

SOURCE_SERVICE_NAME = "scheduler"


@dataclass
class JobContext:
    """What a job may use. Built once by the runner and shared by every job."""

    database: Database
    settings: Settings
    http_client: httpx.AsyncClient
    # Only the event-stream jobs use it (trim_event_stream, event_stream_health).
    event_bus: EventBus | None = None


class ScheduledJob(ABC):
    """Define the name, schedule, and one-run operation shared by scheduler jobs."""

    name: str = "unnamed_job"
    interval_seconds: int = 60
    kind: str = (
        "local_sql"  # "local_sql" (our database), "http" (calls another service) or "event_bus" (the stream)
    )
    description: str = ""

    @abstractmethod
    async def run(self, context: JobContext) -> dict:
        """Do the work once. Raise an exception to mark the run as failed."""
