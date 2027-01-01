"""
FACTORY for tools.

The gateway never imports tool classes itself; it asks the registry
"give me the tool called X". To add a tool: write a new Tool class and
add it to TOOL_CLASSES below. Describe its public schema in the shared voice
tool catalog. The factory checks that the implementations match that catalog.
"""

from services.api_service.tools.ask_shopify_store import AskShopifyStoreTool
from services.api_service.tools.base_tool import Tool
from services.api_service.tools.create_support_ticket import CreateSupportTicketTool
from services.api_service.tools.get_call_history import GetCallHistoryTool
from services.api_service.tools.get_company_context import GetCompanyContextTool
from services.api_service.tools.get_customer_memory import GetCustomerMemoryTool
from services.api_service.tools.get_customer_profile import GetCustomerProfileTool
from services.api_service.tools.get_email_context import GetEmailContextTool
from services.api_service.tools.get_order_history import GetOrderHistoryTool
from services.api_service.tools.get_product_info import GetProductInfoTool
from services.api_service.tools.lookup_commerce_customer import LookupCommerceCustomerTool
from services.api_service.tools.lookup_crm_contact import LookupCrmContactTool
from services.api_service.tools.lookup_order import LookupOrderTool
from services.api_service.tools.schedule_callback import ScheduleCallbackTool
from services.api_service.tools.search_knowledge_base import SearchKnowledgeBaseTool
from services.api_service.tools.search_policies import SearchPoliciesTool
from services.api_service.tools.send_email import SendEmailTool
from services.api_service.tools.transfer_to_human import TransferToHumanTool
from shared.voice.tool_catalog import ALL_TOOL_NAMES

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
    LookupCrmContactTool,
    # Company context, policies and customer memory (002-context-agent)
    GetCompanyContextTool,
    SearchPoliciesTool,
    GetOrderHistoryTool,
    GetCustomerMemoryTool,
    GetEmailContextTool,
    SendEmailTool,
    AskShopifyStoreTool,
]


class ToolRegistry:
    """Find a tool implementation by its own declared name."""

    def __init__(self, tools: list[Tool]):
        self._tools_by_name: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self._tools_by_name:
                raise ValueError(f"Duplicate tool name: {tool.name}")
            self._tools_by_name[tool.name] = tool

    def get(self, tool_name: str) -> Tool | None:
        return self._tools_by_name.get(tool_name)

    def names(self) -> list[str]:
        return list(self._tools_by_name.keys())


def create_tool_registry() -> ToolRegistry:
    """Create every tool, failing early if implementation and schema names drift."""
    registry = ToolRegistry([tool_class() for tool_class in TOOL_CLASSES])
    advertised_names = set(ALL_TOOL_NAMES)
    implemented_names = set(registry.names())
    missing_implementations = sorted(advertised_names - implemented_names)
    missing_definitions = sorted(implemented_names - advertised_names)
    if missing_implementations or missing_definitions:
        raise ValueError(
            "Tool catalog and implementations do not match: "
            f"missing implementations={missing_implementations}; "
            f"missing definitions={missing_definitions}"
        )
    return registry
