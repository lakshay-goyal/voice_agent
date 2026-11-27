"""
FACTORY for tools.

The gateway never imports tool classes itself; it asks the registry
"give me the tool called X". To add a tool: write a new Tool class and
add it to TOOL_CLASSES below (and to shared/voice/assistant_builder.py).
"""

from services.api_service.tools.base_tool import Tool
from services.api_service.tools.create_support_ticket import CreateSupportTicketTool
from services.api_service.tools.get_call_history import GetCallHistoryTool
from services.api_service.tools.get_customer_profile import GetCustomerProfileTool
from services.api_service.tools.get_product_info import GetProductInfoTool
from services.api_service.tools.lookup_commerce_customer import LookupCommerceCustomerTool
from services.api_service.tools.lookup_order import LookupOrderTool
from services.api_service.tools.schedule_callback import ScheduleCallbackTool
from services.api_service.tools.search_knowledge_base import SearchKnowledgeBaseTool
from services.api_service.tools.transfer_to_human import TransferToHumanTool

TOOL_CLASSES: list[type[Tool]] = [
    SearchKnowledgeBaseTool,
    GetCustomerProfileTool,
    GetCallHistoryTool,
    CreateSupportTicketTool,
    ScheduleCallbackTool,
    TransferToHumanTool,
    # Commerce / CRM tools (diagram: "RAG / commerce / actions")
    LookupOrderTool,
    GetProductInfoTool,
    LookupCommerceCustomerTool,
]


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        self._tools_by_name = {tool.name: tool for tool in tools}

    def get(self, tool_name: str) -> Tool | None:
        return self._tools_by_name.get(tool_name)

    def names(self) -> list[str]:
        return list(self._tools_by_name.keys())


def create_tool_registry() -> ToolRegistry:
    """Create one instance of every tool."""
    return ToolRegistry([tool_class() for tool_class in TOOL_CLASSES])
