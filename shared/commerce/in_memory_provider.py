"""
Commerce provider that keeps its data in plain dictionaries.

Used by unit tests (no HTTP server needed) and handy for trying things out
in a Python shell. Data is added with `add_order`, `add_product` and `add_customer`.
"""

from uuid import UUID

from shared.commerce.base import CommerceProvider
from shared.commerce.order_sorting import newest_orders_first


class InMemoryCommerceProvider(CommerceProvider):
    """A tiny fake store: one dict of orders, products and customers per store id."""

    def __init__(self):
        # store_id -> {order_id -> order}
        self.orders_by_store: dict[str, dict[str, dict]] = {}
        # store_id -> {product_id -> product}
        self.products_by_store: dict[str, dict[str, dict]] = {}
        # store_id -> {phone -> customer}
        self.customers_by_store: dict[str, dict[str, dict]] = {}

    # ----- setting up test data -----

    def add_order(self, store_id: str, order: dict) -> None:
        self.orders_by_store.setdefault(store_id, {})[order["order_id"]] = order

    def add_product(self, store_id: str, product: dict) -> None:
        self.products_by_store.setdefault(store_id, {})[product["product_id"]] = product

    def add_customer(self, store_id: str, customer: dict) -> None:
        self.customers_by_store.setdefault(store_id, {})[customer["phone"]] = customer

    # ----- the CommerceProvider interface -----

    async def get_order(self, tenant_id: UUID, store_id: str, order_id: str) -> dict | None:
        return self.orders_by_store.get(store_id, {}).get(order_id)

    async def get_product(self, tenant_id: UUID, store_id: str, product_id: str) -> dict | None:
        return self.products_by_store.get(store_id, {}).get(product_id)

    async def search_products(self, tenant_id: UUID, store_id: str, query: str) -> list[dict]:
        wanted = query.strip().lower()
        matches = []
        for product in self.products_by_store.get(store_id, {}).values():
            searchable_text = (product.get("name", "") + " " + product.get("description", "")).lower()
            if wanted and wanted in searchable_text:
                matches.append(product)
        return matches

    async def find_customer_by_phone(self, tenant_id: UUID, store_id: str, phone: str) -> dict | None:
        return self.customers_by_store.get(store_id, {}).get(phone)

    async def list_orders(self, tenant_id: UUID, store_id: str, phone: str, limit: int) -> list[dict]:
        orders = self.orders_by_store.get(store_id, {}).values()
        customer_orders = [order for order in orders if order.get("customer_phone") == phone]
        return newest_orders_first(customer_orders)[:limit]
