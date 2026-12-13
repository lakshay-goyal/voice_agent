"""
Tool: schedule an outbound call back to the customer later.

Side-effect idempotency: the call job uses the idempotency key
"callback:<tool_invocation_id>", so the same tool invocation can never
schedule two callbacks (shared/scheduling returns the existing job).
"""

from datetime import datetime, timedelta, timezone

from services.api_service.tools.base_tool import Tool, ToolArgumentError, ToolContext, require_argument
from shared.scheduling import CallJobRequest, schedule_call_job

MAX_MINUTES = 60 * 24 * 7  # at most one week ahead
MAX_REASON_LENGTH = 500


def build_callback_idempotency_key(tool_invocation_id) -> str | None:
    if tool_invocation_id is None:
        return None
    return f"callback:{tool_invocation_id}"


class ScheduleCallbackTool(Tool):
    """Create a later outbound call for the customer during a live conversation."""

    name = "schedule_callback"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        if context.customer_id is None:
            raise ToolArgumentError("Cannot schedule a callback for an unknown caller")

        try:
            minutes = int(require_argument(arguments, "minutes_from_now"))
        except (TypeError, ValueError):
            raise ToolArgumentError("'minutes_from_now' must be a whole number")
        minutes = max(1, min(minutes, MAX_MINUTES))
        reason = str(require_argument(arguments, "reason"))[:MAX_REASON_LENGTH]

        job_request = CallJobRequest(
            tenant_id=str(context.tenant_id),
            customer_id=context.customer_id,
            agent_config_id=context.agent_config_id,
            reason=f"Callback: {reason}",
            scheduled_at=datetime.now(timezone.utc) + timedelta(minutes=minutes),
            source_service=context.settings.service_name,
            idempotency_key=build_callback_idempotency_key(context.tool_invocation_id),
            correlation_id=context.correlation_id,
        )

        # Job + call_job.scheduled event in ONE transaction (outbox rule).
        async with context.database.transaction() as connection:
            job = await schedule_call_job(connection, job_request)

        return {
            "call_job_id": str(job["id"]),
            "scheduled_at": job["scheduled_at"].isoformat(),
            "message": f"A callback is scheduled in {minutes} minutes.",
        }
