"""
Tool: open a support ticket when the problem cannot be solved during the call.

Side-effect idempotency: the ticket stores the tool_invocation_id (UNIQUE
column), so running the same invocation twice never creates two tickets.
"""

from services.api_service.tools import repository
from services.api_service.tools.base_tool import Tool, ToolContext, require_argument

ALLOWED_PRIORITIES = ("low", "normal", "high")
MAX_SUBJECT_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 4000


class CreateSupportTicketTool(Tool):
    """Open a support ticket for the caller without duplicating a retried request."""

    name = "create_support_ticket"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        subject = str(require_argument(arguments, "subject"))[:MAX_SUBJECT_LENGTH]
        description = str(require_argument(arguments, "description"))[:MAX_DESCRIPTION_LENGTH]
        priority = arguments.get("priority", "normal")
        if priority not in ALLOWED_PRIORITIES:
            priority = "normal"

        # The tool.succeeded event (saved by the gateway) already records this ticket,
        # so no extra event is needed here.
        ticket = await repository.insert_support_ticket(
            context.database,
            tenant_id=context.tenant_id,
            call_id=context.call_id,
            customer_id=context.customer_id,
            tool_invocation_id=context.tool_invocation_id,
            subject=subject,
            description=description,
            priority=priority,
        )
        return {
            "ticket_id": str(ticket["id"]),
            "status": ticket["status"],
            "priority": ticket["priority"],
            "message": "A support ticket was created. Our team will follow up.",
        }
