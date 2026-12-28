"""
Tool: which orders did the caller place recently?

The phone number is NOT a tool argument: it comes from our customers table for the
customer on this call, so nobody can ask for another person's orders.
"""

import asyncio

from services.api_service.tools.base_tool import ToolContext
from services.api_service.tools.commerce_tool_support import (
    NO_STORE_MESSAGE,
    STORE_UNAVAILABLE_MESSAGE,
    CommerceTool,
)
from services.api_service.tools.result_limits import read_result_limit
from shared.commerce.base import CommerceProvider, CommerceUnavailableError
from shared.commerce.store_lookup import find_customer_phone
from shared.telemetry import get_logger, get_tracer

# The provider's own time-out counts per network step, so a store that drips its answer
# could still pass the gateway's 8 seconds. This limits the whole lookup.
STORE_DEADLINE_SECONDS = 5.0
UNKNOWN_CUSTOMER_MESSAGE = "This caller is not a known customer, so there are no orders to look up."

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class GetOrderHistoryTool(CommerceTool):
    """List the caller's own orders, newest first."""

    name = "get_order_history"

    def __init__(
        self,
        commerce_provider: CommerceProvider | None = None,
        deadline_seconds: float = STORE_DEADLINE_SECONDS,
    ):
        super().__init__(commerce_provider)
        self.deadline_seconds = deadline_seconds

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        limit = read_result_limit(arguments)
        if context.customer_id is None:
            return _no_orders(UNKNOWN_CUSTOMER_MESSAGE)
        phone = await find_customer_phone(context.database, context.tenant_id, context.customer_id)
        if not phone:
            return _no_orders(UNKNOWN_CUSTOMER_MESSAGE)
        store_id = await self.store_id_for(context)
        if store_id is None:
            return _no_orders(NO_STORE_MESSAGE)

        with tracer.start_as_current_span("tool.get_order_history") as span:
            span.set_attribute("tenant_id", str(context.tenant_id))
            try:
                async with asyncio.timeout(self.deadline_seconds):
                    orders = await self.commerce_provider(context).list_orders(
                        context.tenant_id, store_id, phone, limit
                    )
            except (CommerceUnavailableError, TimeoutError) as error:
                logger.warning(
                    "Order history unavailable",
                    extra={"tenant_id": str(context.tenant_id), "error_type": type(error).__name__},
                )
                return _no_orders(STORE_UNAVAILABLE_MESSAGE)

        if not orders:
            return _no_orders("The store has no orders for this caller.")
        return {"found": True, "orders": [_describe_order(order) for order in orders[:limit]]}


def _no_orders(message: str) -> dict:
    return {"found": False, "orders": [], "message": message}


def _describe_order(order: dict) -> dict:
    """Only what the agent needs to say; the store's phone number and internal fields stay behind."""
    items = [f"{item.get('quantity', 1)} x {item.get('name', 'item')}" for item in order.get("items") or []]
    return {
        "order_id": order.get("order_id"),
        "status": order.get("status"),
        "estimated_delivery": order.get("eta"),
        "total": order.get("total"),
        "currency": order.get("currency"),
        "items": items,
    }
