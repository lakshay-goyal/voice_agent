"""
Tool: tell the caller where their order is (diagram arrow "Live API lookup" -> Commerce APIs).

Order numbers are easy to guess, so knowing one proves nothing. The order must have been
placed with the phone number of the customer on this call. For everybody else the answer is
the same as for an order that does not exist, so nobody can find out which numbers are real.
"""

import re

from services.api_service.tools.base_tool import ToolContext, require_argument
from services.api_service.tools.commerce_tool_support import (
    NO_STORE_MESSAGE,
    STORE_UNAVAILABLE_MESSAGE,
    CommerceTool,
)
from shared.commerce.base import CommerceUnavailableError
from shared.commerce.store_lookup import find_customer_phone
from shared.telemetry import get_logger, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)

# "1001", "ORD-1001", "ord1001", "order number 1001", "1 0 0 1": an optional word, then only digits.
SPOKEN_ORDER_PATTERN = re.compile(r"(?:ORD(?:ER)?(?:\s+NUMBER)?)?[\s#-]*(\d(?:\s*\d)*)")


def normalize_order_id(spoken_order_id: str) -> str:
    """
    Callers say "order 1001" or "1 0 0 1"; the store uses "ORD-1001".
    A number in any other format is kept (only upper-cased), because another store may use it.
    """
    order_id = spoken_order_id.strip().lstrip("#").upper()
    match = SPOKEN_ORDER_PATTERN.fullmatch(order_id)
    if match is None:
        return order_id
    return "ORD-" + "".join(match.group(1).split())


def is_same_phone(first: str | None, second: str | None) -> bool:
    """Compare digits only, because stores write "+1 (555) 000-0001". An empty phone matches nothing."""
    first_digits = re.sub(r"\D", "", str(first or ""))
    second_digits = re.sub(r"\D", "", str(second or ""))
    return first_digits != "" and first_digits == second_digits


class LookupOrderTool(CommerceTool):
    """Retrieve order status from the tenant's store for the live conversation."""

    name = "lookup_order"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        order_id = normalize_order_id(str(require_argument(arguments, "order_id")))

        store_id = await self.store_id_for(context)
        if store_id is None:
            return {"found": False, "message": NO_STORE_MESSAGE}

        not_found = {
            "found": False,
            "message": f"I could not find order {order_id}. Please check the number.",
        }
        caller_phone = await self._caller_phone(context)
        if caller_phone is None:
            return not_found

        with tracer.start_as_current_span("tool.lookup_order") as span:
            span.set_attribute("tenant_id", str(context.tenant_id))
            try:
                order = await self.commerce_provider(context).get_order(context.tenant_id, store_id, order_id)
            except CommerceUnavailableError:
                return {"found": False, "message": STORE_UNAVAILABLE_MESSAGE}

        if order is None:
            return not_found
        if not is_same_phone(order.get("customer_phone"), caller_phone):
            logger.warning(
                "Order belongs to another customer, not read out",
                extra={"tenant_id": str(context.tenant_id), "call_id": str(context.call_id)},
            )
            return not_found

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

    @staticmethod
    async def _caller_phone(context: ToolContext) -> str | None:
        """The phone on file for the customer of this call (never a tool argument)."""
        if context.customer_id is None:
            return None
        return await find_customer_phone(context.database, context.tenant_id, context.customer_id)
