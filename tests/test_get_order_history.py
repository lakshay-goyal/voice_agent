"""Order history shows only the caller's own orders and survives a store outage; needs reachable Postgres."""

import asyncio
import os
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx

from services.api_service.tools.commerce_tool_support import NO_STORE_MESSAGE, STORE_UNAVAILABLE_MESSAGE
from services.api_service.tools.get_order_history import GetOrderHistoryTool
from shared.commerce.in_memory_provider import InMemoryCommerceProvider
from shared.commerce.mock_http_provider import MockHttpCommerceProvider
from tests.live_tool_support import add_customer, tool_scenario


class SlowCommerceProvider(InMemoryCommerceProvider):
    """A store that never finishes its answer."""

    async def list_orders(self, tenant_id, store_id, phone, limit):
        await asyncio.sleep(60)


def make_order(order_id, placed_at, phone, **changes):
    return {
        "order_id": order_id,
        "placed_at": placed_at,
        "status": "shipped",
        "eta": "2026-12-01",
        "customer_phone": phone,
        "total": 24.99,
        "currency": "USD",
        "items": [{"product_id": "SKU-1", "name": "Mug", "quantity": 2}],
        **changes,
    }


def test_caller_hears_their_own_orders_newest_first():
    async def run():
        async with tool_scenario() as scenario:
            caller = scenario.first
            store = InMemoryCommerceProvider()
            store.add_order(caller.store_id, make_order("ORD-1", "2026-10-01", caller.phone))
            store.add_order(caller.store_id, make_order("ORD-2", "2026-11-01", caller.phone))
            store.add_order(caller.store_id, make_order("ORD-3", "2026-11-02", "+15550009999"))
            # A phone number in the arguments changes nothing: the caller is always the call's customer.
            result = await GetOrderHistoryTool(store).run(
                scenario.context(caller), {"phone": "+15550009999", "limit": 5}
            )
            assert [order["order_id"] for order in result["orders"]] == ["ORD-2", "ORD-1"]
            assert result["found"] is True
            assert result["orders"][0] == {
                "order_id": "ORD-2",
                "status": "shipped",
                "estimated_delivery": "2026-12-01",
                "total": 24.99,
                "currency": "USD",
                "items": ["2 x Mug"],
            }

    asyncio.run(run())


def test_limit_is_kept_between_one_and_ten():
    async def run():
        async with tool_scenario() as scenario:
            caller = scenario.first
            store = InMemoryCommerceProvider()
            for number in range(12):
                store.add_order(
                    caller.store_id, make_order(f"ORD-{number:02}", f"2026-11-{number + 1:02}", caller.phone)
                )
            expected_counts = {0: 1, -3: 1, 99: 10, "3": 3, "many": 5, None: 5, float("inf"): 5}
            for limit, expected_count in expected_counts.items():
                result = await GetOrderHistoryTool(store).run(scenario.context(caller), {"limit": limit})
                assert len(result["orders"]) == expected_count, limit

    asyncio.run(run())


def test_same_phone_at_another_tenant_does_not_show_that_tenants_orders():
    async def run():
        async with tool_scenario() as scenario:
            store = InMemoryCommerceProvider()
            store.add_order(
                scenario.second.store_id, make_order("ORD-9", "2026-11-01", scenario.second.phone)
            )
            own = await GetOrderHistoryTool(store).run(scenario.context(scenario.first), {})
            assert own["found"] is False
            assert own["orders"] == []
            # A customer id of the other tenant is treated like an unknown customer.
            foreign = await GetOrderHistoryTool(store).run(
                scenario.context(scenario.first, customer_id=scenario.second.customer_id), {}
            )
            assert foreign["found"] is False

    asyncio.run(run())


def test_unknown_customer_gets_a_message_instead_of_an_error():
    async def run():
        async with tool_scenario() as scenario:
            context = scenario.context(scenario.first)
            for customer_id in (None, uuid4()):
                context.customer_id = customer_id
                result = await GetOrderHistoryTool(InMemoryCommerceProvider()).run(context, {})
                assert result["found"] is False
                assert "not a known customer" in result["message"]

    asyncio.run(run())


def test_tenant_without_a_store_is_told_so():
    async def run():
        async with tool_scenario() as scenario:
            await scenario.database.execute(
                "DELETE FROM tenant_integrations WHERE tenant_id = $1", scenario.first.tenant_id
            )
            customer_id = await add_customer(
                scenario.database, scenario.first.tenant_id, "+15557770002", None
            )
            result = await GetOrderHistoryTool(InMemoryCommerceProvider()).run(
                scenario.context(scenario.first, customer_id=customer_id), {}
            )
            assert result["message"] == NO_STORE_MESSAGE

    asyncio.run(run())


def test_store_outage_and_slow_store_give_the_spoken_fallback():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async def run():
        async with tool_scenario() as scenario:
            broken_stores = [
                MockHttpCommerceProvider("http://down", transport=httpx.MockTransport(refuse)),
                MockHttpCommerceProvider(
                    "http://broken", transport=httpx.MockTransport(lambda request: httpx.Response(503))
                ),
                MockHttpCommerceProvider(
                    "http://proxy",
                    transport=httpx.MockTransport(lambda request: httpx.Response(200, text="<html>")),
                ),
                SlowCommerceProvider(),
            ]
            for store in broken_stores:
                tool = GetOrderHistoryTool(store, deadline_seconds=0.1)
                result = await tool.run(scenario.context(scenario.first), {})
                assert result == {"found": False, "orders": [], "message": STORE_UNAVAILABLE_MESSAGE}

    asyncio.run(run())
