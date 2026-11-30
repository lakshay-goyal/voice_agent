"""
sweep_stuck_tools - repair tool_invocations stuck in 'requested' (README section 7).

The tool gateway writes `tool.requested` (status 'requested') BEFORE running
a tool and `tool.succeeded` / `tool.failed` after it. If the API process
dies in between, the row stays 'requested' forever and nobody bills or
reports it. This job turns such rows into 'failed' with the error
"timed_out_stuck_in_requested" and emits `tool.failed`, so call lifecycle
and usage metering see a proper end.

Each row is repaired in its OWN transaction (row update + event together),
so one bad row never blocks the others.
"""

from datetime import datetime

from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger, get_tracer

from services.scheduler import repository
from services.scheduler.jobs.base import SOURCE_SERVICE_NAME, JobContext, ScheduledJob
from services.scheduler.metrics import SCHEDULER_STUCK_TOOLS_SWEPT

logger = get_logger(__name__)
tracer = get_tracer(__name__)

STUCK_TOOL_ERROR = "timed_out_stuck_in_requested"
MAX_ROWS_PER_RUN = 200


def build_stuck_tool_failed_payload(tool_name: str, started_at: datetime, finished_at: datetime) -> dict:
    """The `tool.failed` payload (CONTRACTS: {tool_name, error, duration_ms}). Pure function."""
    duration_ms = int((finished_at - started_at).total_seconds() * 1000)
    return {"tool_name": tool_name, "error": STUCK_TOOL_ERROR, "duration_ms": max(duration_ms, 0)}


class SweepStuckToolsJob(ScheduledJob):
    """Mark abandoned tool invocations as failed so they do not remain pending."""

    name = "sweep_stuck_tools"
    interval_seconds = 60
    kind = "local_sql"
    description = "tool_invocations 'requested' longer than stuck_tool_minutes -> 'failed' + tool.failed"

    async def run(self, context: JobContext) -> dict:
        stuck_minutes = context.settings.stuck_tool_minutes
        candidates = await repository.find_stuck_tool_invocations(
            context.database, stuck_minutes, MAX_ROWS_PER_RUN
        )

        swept_count = 0
        for candidate in candidates:
            if await self._sweep_one(context, candidate["tenant_id"], candidate["id"]):
                swept_count += 1

        if swept_count:
            logger.warning("swept stuck tool invocations", extra={"swept_count": swept_count})
        return {"candidates": len(candidates), "swept": swept_count, "stuck_tool_minutes": stuck_minutes}

    async def _sweep_one(self, context: JobContext, tenant_id, tool_invocation_id) -> bool:
        with tracer.start_as_current_span("scheduler.sweep_stuck_tool") as span:
            span.set_attribute("tool_invocation.id", str(tool_invocation_id))
            async with context.database.transaction() as connection:
                row = await repository.mark_tool_invocation_timed_out(
                    connection, tenant_id, tool_invocation_id, STUCK_TOOL_ERROR
                )
                if row is None:
                    return False  # the tool finished meanwhile -> nothing to repair

                event = DomainEvent(
                    event_type=EventType.TOOL_FAILED,
                    source_service=SOURCE_SERVICE_NAME,
                    tenant_id=str(row["tenant_id"]),
                    call_id=str(row["call_id"]) if row["call_id"] else None,
                    tool_invocation_id=str(row["id"]),
                    payload=build_stuck_tool_failed_payload(
                        row["tool_name"], row["started_at"], row["finished_at"]
                    ),
                )
                await save_event_to_outbox(connection, event)

        SCHEDULER_STUCK_TOOLS_SWEPT.inc()
        return True
