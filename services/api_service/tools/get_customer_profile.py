"""Tool: tell the agent who it is talking to (only customers of the call's tenant)."""

from services.api_service.tools import repository
from services.api_service.tools.base_tool import Tool, ToolContext


class GetCustomerProfileTool(Tool):
    """Give the agent the known customer's profile within the call's tenant."""

    name = "get_customer_profile"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        if context.customer_id is None:
            return {"found": False, "message": "This caller is not a known customer."}

        customer = await repository.get_customer_profile(
            context.database, context.tenant_id, context.customer_id
        )
        if customer is None:
            return {"found": False, "message": "Customer profile not found."}

        return {
            "found": True,
            "full_name": customer["full_name"],
            "email": customer["email"],
            "notes": customer["notes"],
            "customer_since": customer["created_at"].date().isoformat(),
        }
