"""
Shared helper for the commerce tools (lookup_order, get_product_info, lookup_commerce_customer).

All three need the same two things:
  1. the tenant's store id - ALWAYS from `tenant_integrations` for the call's tenant,
     never from the tool arguments (so a caller cannot read another tenant's store);
  2. a CommerceProvider - created once from the settings (or handed in by a test).
Putting that in one small base class avoids copying it three times.
"""

from services.api_service.tools.base_tool import Tool, ToolContext
from shared.commerce.base import CommerceProvider
from shared.commerce.factory import create_commerce_provider
from shared.commerce.store_lookup import find_store_id_for_tenant

# Spoken by the agent when the store cannot be reached, instead of an awkward silence.
STORE_UNAVAILABLE_MESSAGE = (
    "I can't reach the store system right now. Offer to have someone call the customer back."
)
NO_STORE_MESSAGE = "This business has no online store connected, so I can't look that up."


class CommerceTool(Tool):
    """Base class for tools that read from the tenant's commerce store."""

    def __init__(self, commerce_provider: CommerceProvider | None = None):
        # Tests pass an InMemoryCommerceProvider; in production it is created on first use.
        self._commerce_provider = commerce_provider

    def commerce_provider(self, context: ToolContext) -> CommerceProvider:
        if self._commerce_provider is None:
            self._commerce_provider = create_commerce_provider(context.settings)
        return self._commerce_provider

    async def store_id_for(self, context: ToolContext) -> str | None:
        return await find_store_id_for_tenant(context.database, context.tenant_id)
