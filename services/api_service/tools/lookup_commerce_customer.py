"""
Tool: what does the store know about the caller (loyalty tier, recent orders)?

The phone number is NOT a tool argument: we read it from OUR customers table
using the call's customer id and tenant. So the agent can only ever look up
the person who is actually on the call, in their own tenant's store.
"""

from services.api_service.tools.base_tool import ToolContext
from services.api_service.tools.commerce_tool_support import (
    NO_STORE_MESSAGE,
    STORE_UNAVAILABLE_MESSAGE,
    CommerceTool,
)
from shared.commerce.base import CommerceUnavailableError
from shared.commerce.store_lookup import find_customer_phone
from shared.telemetry import get_tracer

MAX_SPOKEN_ORDERS = 3

tracer = get_tracer(__name__)


class LookupCommerceCustomerTool(CommerceTool):
    """Retrieve the caller's customer details and recent orders from the store."""

    name = "lookup_commerce_customer"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        if context.customer_id is None:
            return {"found": False, "message": "This caller is not a known customer."}

        phone = await find_customer_phone(context.database, context.tenant_id, context.customer_id)
        if phone is None:
            return {"found": False, "message": "This caller is not a known customer."}

        store_id = await self.store_id_for(context)
        if store_id is None:
            return {"found": False, "message": NO_STORE_MESSAGE}

        with tracer.start_as_current_span("tool.lookup_commerce_customer") as span:
            span.set_attribute("tenant_id", str(context.tenant_id))
            try:
                customer = await self.commerce_provider(context).find_customer_by_phone(
                    context.tenant_id, store_id, phone
                )
            except CommerceUnavailableError:
                return {"found": False, "message": STORE_UNAVAILABLE_MESSAGE}

        if customer is None:
            return {"found": False, "message": "The store has no account for this caller."}

        recent_orders = []
        for order in customer.get("orders", [])[:MAX_SPOKEN_ORDERS]:
            recent_orders.append({"order_id": order.get("order_id"), "status": order.get("status")})

        return {
            "found": True,
            "name": customer.get("name"),
            "loyalty_tier": customer.get("loyalty_tier"),
            "recent_orders": recent_orders,
        }
