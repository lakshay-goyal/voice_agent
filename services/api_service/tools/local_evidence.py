"""
LocalEvidenceCollector - what our own tools know about a question, without the context agent.

It runs the four read tools directly, not through the gateway, because the caller
asked for ONE tool. That makes it responsible for the gateway's permission check:
a tool that the tenant or the agent config switched off is never run here either,
otherwise get_company_context would be a way around that switch.
"""

import asyncio
from dataclasses import dataclass

from services.api_service.tools.authorization import ToolAuthorizer
from services.api_service.tools.base_tool import Tool, ToolContext
from services.api_service.tools.get_customer_memory import GetCustomerMemoryTool
from services.api_service.tools.get_email_context import GetEmailContextTool
from services.api_service.tools.get_order_history import GetOrderHistoryTool
from services.api_service.tools.search_policies import SearchPoliciesTool
from shared.telemetry import get_logger

PART_TIMEOUT_SECONDS = 3.0
MAX_ORDERS = 5
MAX_EMAILS = 5

NOT_ALLOWED_NOTE = "This information is not available on this call."
NOT_CHECKED_NOTE = "This could not be checked right now. Do not say that there is nothing."
NOTHING_FOUND_NOTE = "Nothing was found."

logger = get_logger(__name__)


@dataclass(frozen=True)
class LocalEvidence:
    """The facts per part, plus a note for every empty part: "nothing" and "not checked" are different."""

    parts: dict[str, list]
    notes: dict[str, str]


class LocalEvidenceCollector:
    """Collect policies, orders, memories and e-mails at the same time; one failure never hurts the others."""

    def __init__(
        self, tools: dict[str, Tool] | None = None, part_timeout_seconds: float = PART_TIMEOUT_SECONDS
    ):
        # The key is the name of the part, both in the evidence and in the tool's own result.
        self.tools = tools or {
            "policies": SearchPoliciesTool(),
            "orders": GetOrderHistoryTool(),
            "memories": GetCustomerMemoryTool(),
            "emails": GetEmailContextTool(),
        }
        self.part_timeout_seconds = part_timeout_seconds

    async def collect(self, context: ToolContext, question: str) -> LocalEvidence:
        arguments = {
            "policies": {"query": question},
            "orders": {"limit": MAX_ORDERS},
            "memories": {"query": question},
            "emails": {"limit": MAX_EMAILS},
        }
        names = list(self.tools)
        results = await asyncio.gather(
            *(self._collect_part(context, name, self.tools[name], arguments[name]) for name in names)
        )
        return LocalEvidence(
            parts={name: items for name, (items, _) in zip(names, results, strict=True)},
            notes={name: note for name, (_, note) in zip(names, results, strict=True) if note},
        )

    async def _collect_part(
        self, context: ToolContext, part_name: str, tool: Tool, arguments: dict
    ) -> tuple[list, str | None]:
        """Return (items, note). Never raises, because a caller is waiting for the other parts."""
        try:
            async with asyncio.timeout(self.part_timeout_seconds):
                decision = await ToolAuthorizer(context.database).authorize(
                    context.tenant_id, context.agent_config_id, tool.name
                )
                if not decision.allowed:
                    return [], NOT_ALLOWED_NOTE
                result = await tool.run(context, arguments)
        except Exception as error:  # noqa: BLE001 - a broken part becomes a note, not a failed answer
            logger.warning(
                "Local evidence part failed",
                extra={
                    "tool_name": tool.name,
                    "tenant_id": str(context.tenant_id),
                    "error_type": type(error).__name__,
                },
            )
            return [], NOT_CHECKED_NOTE
        items = result.get(part_name) or []
        return items, None if items else result.get("message", NOTHING_FOUND_NOTE)
