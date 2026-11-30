"""
Unit tests for the commerce providers, the factory, the fake store API and the commerce tools.

No Docker needed: the HTTP provider talks to the commerce-mock routes in-process
(httpx.ASGITransport), and the tools get a tiny fake database.
"""

import asyncio
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from services.api_service.tools.base_tool import ToolArgumentError, ToolContext
from services.api_service.tools.get_product_info import GetProductInfoTool
from services.api_service.tools.lookup_commerce_customer import LookupCommerceCustomerTool
from services.api_service.tools.lookup_order import LookupOrderTool, normalize_order_id
from services.commerce_mock.routes import router as commerce_mock_router
from services.commerce_mock.store_data import StoreData
from shared.commerce.base import CommerceUnavailableError
from shared.commerce.factory import create_commerce_provider
from shared.commerce.in_memory_provider import InMemoryCommerceProvider
from shared.commerce.mock_http_provider import MockHttpCommerceProvider
from shared.config import Settings

ACME_TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
GLOBEX_TENANT_ID = UUID("00000000-0000-0000-0000-000000000002")
ALICE_CUSTOMER_ID = UUID("11111111-1111-1111-1111-111111111111")


def run(coroutine):
    return asyncio.run(coroutine)


# ----- factory -----


def test_factory_creates_http_provider_for_mock():
    provider = create_commerce_provider(
        Settings(commerce_provider="mock", commerce_base_url="http://store:8130/")
    )
    assert isinstance(provider, MockHttpCommerceProvider)
    assert provider.base_url == "http://store:8130"


def test_factory_creates_in_memory_provider():
    assert isinstance(
        create_commerce_provider(Settings(commerce_provider="memory")), InMemoryCommerceProvider
    )


def test_factory_rejects_unknown_provider():
    with pytest.raises(ValueError):
        create_commerce_provider(Settings(commerce_provider="shopify-typo"))


# ----- in-memory provider -----


def make_in_memory_store() -> InMemoryCommerceProvider:
    provider = InMemoryCommerceProvider()
    provider.add_order(
        "acme-store", {"order_id": "ORD-1", "status": "shipped", "eta": "2026-12-01", "items": []}
    )
    provider.add_product(
        "acme-store",
        {
            "product_id": "P-1",
            "name": "Blue Mug",
            "description": "ceramic",
            "price": 9.5,
            "currency": "USD",
            "in_stock": True,
        },
    )
    provider.add_customer(
        "acme-store",
        {
            "name": "Alice",
            "phone": "+15550000001",
            "loyalty_tier": "gold",
            "orders": [{"order_id": "ORD-1", "status": "shipped"}],
        },
    )
    return provider


def test_in_memory_provider_finds_data_only_in_its_store():
    provider = make_in_memory_store()
    assert run(provider.get_order(ACME_TENANT_ID, "acme-store", "ORD-1"))["status"] == "shipped"
    assert run(provider.get_order(GLOBEX_TENANT_ID, "globex-store", "ORD-1")) is None
    assert run(provider.search_products(ACME_TENANT_ID, "acme-store", "mug"))[0]["product_id"] == "P-1"
    assert run(provider.search_products(ACME_TENANT_ID, "acme-store", "")) == []
    assert (
        run(provider.find_customer_by_phone(ACME_TENANT_ID, "acme-store", "+15550000001"))["name"] == "Alice"
    )


# ----- HTTP provider against the real commerce-mock routes (in-process) -----


def make_http_provider() -> MockHttpCommerceProvider:
    app = FastAPI()
    app.include_router(commerce_mock_router)
    app.state.store_data = StoreData()
    return MockHttpCommerceProvider("http://commerce-mock", transport=httpx.ASGITransport(app=app))


def test_http_provider_reads_orders_products_and_customers():
    provider = make_http_provider()
    order = run(provider.get_order(ACME_TENANT_ID, "acme-store", "ORD-1001"))
    assert order["status"] == "processing"
    assert run(provider.get_order(ACME_TENANT_ID, "acme-store", "ORD-9999")) is None
    # A globex order is not visible through the acme store.
    assert run(provider.get_order(ACME_TENANT_ID, "acme-store", "ORD-2001")) is None

    product = run(provider.get_product(ACME_TENANT_ID, "acme-store", "SKU-200"))
    assert product["in_stock"] is False
    products = run(provider.search_products(ACME_TENANT_ID, "acme-store", "headphones"))
    assert [found["product_id"] for found in products] == ["SKU-100"]

    customer = run(provider.find_customer_by_phone(ACME_TENANT_ID, "acme-store", "+15550000001"))
    assert customer["name"] == "Alice Johnson"
    assert customer["orders"][0]["order_id"] == "ORD-1001"


def test_http_provider_path_injection_is_encoded():
    provider = make_http_provider()
    assert run(provider.get_order(ACME_TENANT_ID, "acme-store", "../products/SKU-100")) is None


def test_http_provider_raises_when_store_is_down():
    def always_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    provider = MockHttpCommerceProvider("http://down", transport=httpx.MockTransport(always_fail))
    with pytest.raises(CommerceUnavailableError):
        run(provider.get_order(ACME_TENANT_ID, "acme-store", "ORD-1001"))


# ----- commerce tools (store id comes from the database, never from arguments) -----


class FakeDatabase:
    """Answers the two lookups the commerce tools make (store id, customer phone)."""

    def __init__(self, store_by_tenant: dict, phone_by_customer: dict):
        self.store_by_tenant = store_by_tenant
        self.phone_by_customer = phone_by_customer

    async def fetchval(self, query: str, *args):
        if "tenant_integrations" in query:
            return self.store_by_tenant.get(args[0])
        customer_id, tenant_id = args
        return self.phone_by_customer.get((tenant_id, customer_id))


def make_context(tenant_id: UUID, customer_id: UUID | None = None) -> ToolContext:
    database = FakeDatabase(
        store_by_tenant={ACME_TENANT_ID: "acme-store"},
        phone_by_customer={(ACME_TENANT_ID, ALICE_CUSTOMER_ID): "+15550000001"},
    )
    return ToolContext(
        database=database,
        settings=Settings(commerce_provider="memory"),
        tenant_id=tenant_id,
        call_id=None,
        customer_id=customer_id,
        agent_config_id=None,
        correlation_id=None,
    )


def test_normalize_order_id_accepts_spoken_forms():
    assert normalize_order_id("1001") == "ORD-1001"
    assert normalize_order_id(" #ord-1001 ") == "ORD-1001"


def test_lookup_order_tool_uses_tenant_store():
    tool = LookupOrderTool(make_in_memory_store())
    result = run(tool.run(make_context(ACME_TENANT_ID), {"order_id": "ord-1"}))
    assert result["found"] is True
    assert result["status"] == "shipped"

    # Globex has no store connected in this fake database -> no lookup at all.
    other_tenant_result = run(tool.run(make_context(GLOBEX_TENANT_ID), {"order_id": "ORD-1"}))
    assert other_tenant_result["found"] is False


def test_lookup_order_tool_needs_order_id():
    with pytest.raises(ToolArgumentError):
        run(LookupOrderTool(make_in_memory_store()).run(make_context(ACME_TENANT_ID), {}))


def test_get_product_info_tool_by_query_and_by_id():
    tool = GetProductInfoTool(make_in_memory_store())
    by_query = run(tool.run(make_context(ACME_TENANT_ID), {"query": "mug"}))
    assert by_query["products"][0]["name"] == "Blue Mug"
    by_id = run(tool.run(make_context(ACME_TENANT_ID), {"product_id": "P-1"}))
    assert by_id["products"][0]["price"] == 9.5
    with pytest.raises(ToolArgumentError):
        run(tool.run(make_context(ACME_TENANT_ID), {}))


def test_lookup_commerce_customer_tool_uses_callers_phone():
    tool = LookupCommerceCustomerTool(make_in_memory_store())
    result = run(tool.run(make_context(ACME_TENANT_ID, ALICE_CUSTOMER_ID), {"phone": "+19999999999"}))
    assert result == {
        "found": True,
        "name": "Alice",
        "loyalty_tier": "gold",
        "recent_orders": [{"order_id": "ORD-1", "status": "shipped"}],
    }

    unknown_caller = run(tool.run(make_context(ACME_TENANT_ID, None), {}))
    assert unknown_caller["found"] is False
