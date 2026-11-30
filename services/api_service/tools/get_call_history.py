"""Tool: summaries of the customer's previous calls (same tenant only), so the agent has context."""

from services.api_service.tools import repository
from services.api_service.tools.base_tool import Tool, ToolContext

DEFAULT_LIMIT = 5
MAX_LIMIT = 10


def _read_limit(arguments: dict) -> int:
    """The LLM might send a string or a crazy number - keep it between 1 and MAX_LIMIT."""
    try:
        limit = int(arguments.get("limit", DEFAULT_LIMIT))
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    return max(1, min(limit, MAX_LIMIT))


class GetCallHistoryTool(Tool):
    """Give the agent context from this customer's earlier finalized calls."""

    name = "get_call_history"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        if context.customer_id is None:
            return {"calls": [], "message": "This caller is not a known customer, so there is no history."}

        rows = await repository.list_finalized_calls(
            context.database, context.tenant_id, context.customer_id, context.call_id, _read_limit(arguments)
        )
        calls = []
        for row in rows:
            calls.append(
                {
                    "date": row["started_at"].isoformat() if row["started_at"] else None,
                    "direction": row["direction"],
                    "duration_seconds": row["duration_seconds"],
                    "summary": row["summary"] or "No summary available.",
                }
            )
        return {"calls": calls, "count": len(calls)}
