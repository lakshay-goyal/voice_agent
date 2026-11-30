"""Tool: answer product questions (price, stock) from the tenant's store, by product id or by search words."""

from services.api_service.tools.base_tool import ToolArgumentError, ToolContext
from services.api_service.tools.commerce_tool_support import (
    NO_STORE_MESSAGE,
    STORE_UNAVAILABLE_MESSAGE,
    CommerceTool,
)
from shared.commerce.base import CommerceUnavailableError
from shared.telemetry import get_tracer

# The agent reads results aloud, so a few matches is plenty.
MAX_SPOKEN_PRODUCTS = 3

tracer = get_tracer(__name__)


def speakable_product(product: dict) -> dict:
    """Only the fields the agent needs to answer on the phone."""
    return {
        "product_id": product.get("product_id"),
        "name": product.get("name"),
        "price": product.get("price"),
        "currency": product.get("currency"),
        "in_stock": product.get("in_stock"),
    }


class GetProductInfoTool(CommerceTool):
    """Answer product questions using the tenant store's prices and availability."""

    name = "get_product_info"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        product_id = str(arguments.get("product_id") or "").strip()
        query = str(arguments.get("query") or "").strip()
        if not product_id and not query:
            raise ToolArgumentError("Give either 'product_id' or 'query'")

        store_id = await self.store_id_for(context)
        if store_id is None:
            return {"found": False, "message": NO_STORE_MESSAGE}

        provider = self.commerce_provider(context)
        with tracer.start_as_current_span("tool.get_product_info") as span:
            span.set_attribute("tenant_id", str(context.tenant_id))
            span.set_attribute("commerce.by_id", bool(product_id))
            try:
                if product_id:
                    product = await provider.get_product(context.tenant_id, store_id, product_id)
                    products = [product] if product else []
                else:
                    products = await provider.search_products(context.tenant_id, store_id, query)
            except CommerceUnavailableError:
                return {"found": False, "message": STORE_UNAVAILABLE_MESSAGE}

        if not products:
            return {"found": False, "message": "I could not find a matching product."}

        spoken_products = []
        for product in products[:MAX_SPOKEN_PRODUCTS]:
            spoken_products.append(speakable_product(product))
        return {"found": True, "products": spoken_products}
