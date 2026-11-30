"""
Tool: hand the caller over to a human support agent (live transfer).

The agent only gives a `reason`. The number we forward to is ALWAYS the
tenant's approved default destination (`transfer_destinations`), never a
number from the tool arguments - otherwise a prompt-injected LLM could
forward callers anywhere.

Idempotent: the transfer row is keyed by the provider's tool call id, so a
retried webhook returns the same transfer and saves no second event.
"""

from services.api_service.tools.base_tool import Tool, ToolContext, require_argument
from services.api_service.transfers import service as transfer_service


class TransferToHumanTool(Tool):
    """Request a live handoff to an approved human support destination."""

    name = "transfer_to_human"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        reason = str(require_argument(arguments, "reason"))
        if context.call_id is None:
            raise ValueError("A transfer is only possible during a call")

        # One transaction: transfer row + call.transfer_requested event.
        async with context.database.transaction() as conn:
            idempotency_key = await transfer_service.lookup_idempotency_key(
                conn, context.tenant_id, context.tool_invocation_id
            )
            result = await transfer_service.request_transfer(
                conn,
                tenant_id=context.tenant_id,
                call_id=context.call_id,
                customer_id=context.customer_id,
                reason=reason,
                provider_tool_call_id=idempotency_key,
                source_service=context.settings.service_name,
            )

        return {
            "transfer_requested": True,
            "destination_number": result.destination_number,
            "message": transfer_service.TRANSFER_MESSAGE,
        }
