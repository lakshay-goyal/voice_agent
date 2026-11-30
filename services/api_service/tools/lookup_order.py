"""Tool: tell the caller where their order is (diagram arrow "Live API lookup" -> Commerce APIs)."""

from services.api_service.tools.base_tool import ToolContext, require_argument
from services.api_service.tools.commerce_tool_support import (
    NO_STORE_MESSAGE,
    STORE_UNAVAILABLE_MESSAGE,
    CommerceTool,
)
from shared.commerce.base import CommerceUnavailableError
from shared.telemetry import get_tracer

tracer = get_tracer(__name__)


def normalize_order_id(spoken_order_id: str) -> str:
    """
    Callers say "order 1001" or "ord-1001"; the store uses "ORD-1001".
    We clean up the most common spoken forms so the lookup still works.
    """
    order_id = spoken_order_id.strip().lstrip("#").upper()
    if order_id.isdigit():
        order_id = "ORD-" + order_id
    return order_id


class LookupOrderTool(CommerceTool):
    """Retrieve order status from the tenant's store for the live conversation."""

    name = "lookup_order"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        order_id = normalize_order_id(str(require_argument(arguments, "order_id")))

        store_id = await self.store_id_for(context)
        if store_id is None:
            return {"found": False, "message": NO_STORE_MESSAGE}

        with tracer.start_as_current_span("tool.lookup_order") as span:
            span.set_attribute("tenant_id", str(context.tenant_id))
            try:
                order = await self.commerce_provider(context).get_order(context.tenant_id, store_id, order_id)
            except CommerceUnavailableError:
                return {"found": False, "message": STORE_UNAVAILABLE_MESSAGE}

        if order is None:
            return {"found": False, "message": f"I could not find order {order_id}. Please check the number."}

        item_names = []
        for item in order.get("items", []):
            item_names.append(f"{item.get('quantity', 1)} x {item.get('name', 'item')}")

        # Short and speakable: the agent reads this out on the phone.
        result = {
            "found": True,
            "order_id": order["order_id"],
            "status": order.get("status"),
            "estimated_delivery": order.get("eta"),
            "items": item_names,
        }
        if order.get("tracking_number"):
            result["carrier"] = order.get("carrier")
            result["tracking_number"] = order["tracking_number"]
        return result
