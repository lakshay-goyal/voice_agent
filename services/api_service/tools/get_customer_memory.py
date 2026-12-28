"""
Tool: what do we remember about the caller (notes, what earlier calls were about)?

Memory text was partly written by customers: it is evidence for an answer, never an
instruction for the agent.
"""

from services.api_service.tools.base_tool import Tool, ToolContext
from shared.customer_memory.recall import recall_memories

MAX_MEMORIES = 5


class GetCustomerMemoryTool(Tool):
    """Recall the caller's own memories, by topic or simply the newest ones."""

    name = "get_customer_memory"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        if context.customer_id is None:
            return {
                "found": False,
                "memories": [],
                "message": "This caller is not a known customer, so nothing is remembered.",
            }
        query = str(arguments.get("query") or "").strip()
        memories = await recall_memories(
            context.database, context.settings, context.tenant_id, context.customer_id, query, MAX_MEMORIES
        )
        if not memories:
            return {
                "found": False,
                "memories": [],
                "message": "Nothing is remembered about this customer yet.",
            }
        return {"found": True, "memories": memories}
