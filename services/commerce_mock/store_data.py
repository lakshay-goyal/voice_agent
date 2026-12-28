"""
The fake store's data, kept in memory.

Two stores exist, one per demo tenant (see `tenant_integrations` in migration 002):
  - acme-store   (tenant acme)
  - globex-store (tenant globex)

The data is deterministic so demos and tests always see the same answers.
Customers are keyed by phone number; the phones below match the demo seed
customers (scripts/seed_data.py). Extra customers can be registered at
runtime with `POST /stores/{store_id}/customers`.

Restarting the service resets everything to these defaults (it is a mock).
"""

import copy

from shared.commerce.order_sorting import newest_orders_first

ACME_STORE_ID = "acme-store"
GLOBEX_STORE_ID = "globex-store"


def _acme_products() -> list[dict]:
    return [
        {
            "product_id": "SKU-100",
            "name": "Wireless Headphones",
            "description": "Noise cancelling over-ear headphones",
            "price": 129.99,
            "currency": "USD",
            "stock_quantity": 14,
        },
        {
            "product_id": "SKU-200",
            "name": "Phone Charger",
            "description": "Fast USB-C wall charger, 30 watt",
            "price": 24.99,
            "currency": "USD",
            "stock_quantity": 0,
        },
        {
            "product_id": "SKU-300",
            "name": "Laptop Stand",
            "description": "Adjustable aluminium laptop stand",
            "price": 49.00,
            "currency": "USD",
            "stock_quantity": 6,
        },
    ]


def _acme_customers() -> list[dict]:
    return [
        {
            "customer_id": "CUST-1",
            "name": "Alice Johnson",
            "phone": "+15550000001",
            "email": "alice@example.com",
            "loyalty_tier": "gold",
        },
        {
            "customer_id": "CUST-2",
            "name": "Bob Smith",
            "phone": "+15550000002",
            "email": "bob@example.com",
            "loyalty_tier": "standard",
        },
        {
            "customer_id": "CUST-3",
            "name": "Carol Lee",
            "phone": "+15550000003",
            "email": "carol@example.com",
            "loyalty_tier": "silver",
        },
        {
            "customer_id": "CUST-4",
            "name": "Dan Brown",
            "phone": "+15550100001",
            "email": "dan@example.com",
            "loyalty_tier": "standard",
        },
    ]


def _acme_orders() -> list[dict]:
    return [
        {
            "order_id": "ORD-1001",
            "placed_at": "2026-11-25",
            "status": "processing",
            "eta": "2026-12-03",
            "customer_phone": "+15550000001",
            "total": 129.99,
            "currency": "USD",
            "items": [{"product_id": "SKU-100", "name": "Wireless Headphones", "quantity": 1}],
        },
        {
            # Alice's older order, so an order history has more than one entry.
            "order_id": "ORD-0987",
            "placed_at": "2026-10-02",
            "status": "delivered",
            "eta": "2026-10-06",
            "customer_phone": "+15550000001",
            "total": 73.99,
            "currency": "USD",
            "items": [
                {"product_id": "SKU-200", "name": "Phone Charger", "quantity": 1},
                {"product_id": "SKU-300", "name": "Laptop Stand", "quantity": 1},
            ],
        },
        {
            "order_id": "ORD-1002",
            "placed_at": "2026-11-22",
            "status": "shipped",
            "eta": "2026-11-28",
            "customer_phone": "+15550000002",
            "total": 74.98,
            "currency": "USD",
            "carrier": "UPS",
            "tracking_number": "1Z999AA10123456784",
            "items": [
                {"product_id": "SKU-200", "name": "Phone Charger", "quantity": 1},
                {"product_id": "SKU-300", "name": "Laptop Stand", "quantity": 1},
            ],
        },
        {
            "order_id": "ORD-1003",
            "placed_at": "2026-11-14",
            "status": "delivered",
            "eta": "2026-11-20",
            "customer_phone": "+15550000003",
            "total": 49.00,
            "currency": "USD",
            "items": [{"product_id": "SKU-300", "name": "Laptop Stand", "quantity": 1}],
        },
        {
            "order_id": "ORD-1004",
            "placed_at": "2026-11-30",
            "status": "delayed",
            "eta": "2026-12-10",
            "customer_phone": "+15550100001",
            "total": 24.99,
            "currency": "USD",
            "items": [{"product_id": "SKU-200", "name": "Phone Charger", "quantity": 1}],
        },
    ]


def _globex_products() -> list[dict]:
    return [
        {
            "product_id": "GX-10",
            "name": "Smart Thermostat",
            "description": "Wi-Fi thermostat with app control",
            "price": 199.00,
            "currency": "USD",
            "stock_quantity": 3,
        },
        {
            "product_id": "GX-20",
            "name": "Door Sensor",
            "description": "Battery powered smart door sensor",
            "price": 19.50,
            "currency": "USD",
            "stock_quantity": 40,
        },
    ]


def _globex_customers() -> list[dict]:
    return [
        {
            "customer_id": "GX-CUST-1",
            "name": "Dan Brown",
            "phone": "+15550001001",
            "email": "dan@example.com",
            "loyalty_tier": "standard",
        },
        {
            "customer_id": "GX-CUST-2",
            "name": "Erin Park",
            "phone": "+15550001002",
            "email": "erin@example.com",
            "loyalty_tier": "gold",
        },
    ]


def _globex_orders() -> list[dict]:
    return [
        {
            "order_id": "ORD-2001",
            "placed_at": "2026-11-27",
            "status": "processing",
            "eta": "2026-12-05",
            "customer_phone": "+15550001001",
            "total": 199.00,
            "currency": "USD",
            "items": [{"product_id": "GX-10", "name": "Smart Thermostat", "quantity": 1}],
        },
        {
            "order_id": "ORD-2002",
            "placed_at": "2026-11-23",
            "status": "shipped",
            "eta": "2026-11-29",
            "customer_phone": "+15550001002",
            "total": 39.00,
            "currency": "USD",
            "carrier": "FedEx",
            "tracking_number": "7489 1234 5678",
            "items": [{"product_id": "GX-20", "name": "Door Sensor", "quantity": 2}],
        },
    ]


class StoreData:
    """
    All stores' orders, products and customers.

    Every method takes the store id first, so one store can never see
    another store's data (the same rule as tenant isolation in our own database).
    """

    def __init__(self):
        self.orders: dict[str, dict[str, dict]] = {ACME_STORE_ID: {}, GLOBEX_STORE_ID: {}}
        self.products: dict[str, dict[str, dict]] = {ACME_STORE_ID: {}, GLOBEX_STORE_ID: {}}
        self.customers: dict[str, dict[str, dict]] = {ACME_STORE_ID: {}, GLOBEX_STORE_ID: {}}
        # CRM side: store_id -> {call_id -> call outcome written by the post-call processor}
        self.call_outcomes: dict[str, dict[str, dict]] = {ACME_STORE_ID: {}, GLOBEX_STORE_ID: {}}
        self._load_defaults()

    def _load_defaults(self) -> None:
        for order in _acme_orders():
            self.orders[ACME_STORE_ID][order["order_id"]] = order
        for product in _acme_products():
            self.products[ACME_STORE_ID][product["product_id"]] = product
        for customer in _acme_customers():
            self.customers[ACME_STORE_ID][customer["phone"]] = customer
        for order in _globex_orders():
            self.orders[GLOBEX_STORE_ID][order["order_id"]] = order
        for product in _globex_products():
            self.products[GLOBEX_STORE_ID][product["product_id"]] = product
        for customer in _globex_customers():
            self.customers[GLOBEX_STORE_ID][customer["phone"]] = customer

    def store_exists(self, store_id: str) -> bool:
        return store_id in self.orders

    # ----- reading (copies, so callers cannot change our data by accident) -----

    def get_order(self, store_id: str, order_id: str) -> dict | None:
        order = self.orders.get(store_id, {}).get(order_id)
        return copy.deepcopy(order) if order else None

    def get_product(self, store_id: str, product_id: str) -> dict | None:
        product = self.products.get(store_id, {}).get(product_id)
        return self._with_stock_flag(product) if product else None

    def search_products(self, store_id: str, query: str) -> list[dict]:
        wanted = query.strip().lower()
        matches = []
        for product in self.products.get(store_id, {}).values():
            searchable_text = (product["name"] + " " + product["description"]).lower()
            if wanted == "" or wanted in searchable_text:
                matches.append(self._with_stock_flag(product))
        return matches

    def find_customer_by_phone(self, store_id: str, phone: str) -> dict | None:
        customer = self.customers.get(store_id, {}).get(phone)
        if customer is None:
            return None
        result = copy.deepcopy(customer)
        result["orders"] = self._order_summaries_for_phone(store_id, phone)
        return result

    def list_orders_for_phone(self, store_id: str, phone: str) -> list[dict]:
        """Every order of one customer, newest first."""
        orders_for_phone = [
            order for order in self.orders.get(store_id, {}).values() if order["customer_phone"] == phone
        ]
        return copy.deepcopy(newest_orders_first(orders_for_phone))

    def find_latest_order_for_phone(self, store_id: str, phone: str) -> dict | None:
        """Used by the webhook simulator when no order id is given."""
        orders = self.list_orders_for_phone(store_id, phone)
        return orders[0] if orders else None

    # ----- changing -----

    def add_customer(self, store_id: str, customer: dict) -> dict:
        """Register (or replace) a customer, keyed by phone number."""
        self.customers.setdefault(store_id, {})[customer["phone"]] = customer
        return copy.deepcopy(customer)

    def set_order_status(self, store_id: str, order_id: str, status: str) -> None:
        """Keep the fake store consistent with the webhooks it sends (e.g. 'shipped')."""
        order = self.orders.get(store_id, {}).get(order_id)
        if order is not None:
            order["status"] = status

    def save_call_outcome(self, store_id: str, call_id: str, call_outcome: dict) -> bool:
        """
        Record (or replace) the outcome of one call on the customer. Keyed by call id,
        so sending the same call again never adds a second entry. Returns True when it is new.
        """
        outcomes = self.call_outcomes.setdefault(store_id, {})
        is_new = call_id not in outcomes
        outcomes[call_id] = copy.deepcopy(call_outcome)
        return is_new

    def list_call_outcomes(self, store_id: str, phone: str) -> list[dict]:
        """All recorded call outcomes of one customer (oldest first)."""
        return [
            copy.deepcopy(outcome)
            for outcome in self.call_outcomes.get(store_id, {}).values()
            if outcome["customer_phone"] == phone
        ]

    # ----- helpers -----

    def _order_summaries_for_phone(self, store_id: str, phone: str) -> list[dict]:
        return [
            {"order_id": order["order_id"], "status": order["status"], "eta": order["eta"]}
            for order in self.list_orders_for_phone(store_id, phone)
        ]

    @staticmethod
    def _with_stock_flag(product: dict) -> dict:
        result = copy.deepcopy(product)
        result["in_stock"] = product["stock_quantity"] > 0
        return result
