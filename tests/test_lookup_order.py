"""
lookup_order only tells callers about their OWN orders, and understands spoken order numbers.

No Docker needed: the store is the in-memory provider and the database is a tiny fake.
"""

import asyncio
import os
from uuid import UUID

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.api_service.tools.base_tool import ToolArgumentError, ToolContext
from services.api_service.tools.lookup_order import LookupOrderTool, normalize_order_id
from shared.commerce.in_memory_provider import InMemoryCommerceProvider
from shared.config import Settings

ACME_TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
GLOBEX_TENANT_ID = UUID("00000000-0000-0000-0000-000000000002")
ALICE_ID = UUID("11111111-1111-1111-1111-111111111111")
BOB_ID = UUID("22222222-2222-2222-2222-222222222222")
ALICE_PHONE = "+15550000001"


class FakeDatabase:
    """Answers the two lookups the tool makes: the tenant's store id and the customer's phone."""

    def __init__(self):
        self.phone_by_customer = {
            (ACME_TENANT_ID, ALICE_ID): ALICE_PHONE,
            (ACME_TENANT_ID, BOB_ID): "+15550000002",
        }

    async def fetchval(self, query: str, *args):
        if "tenant_integrations" in query:
            return "acme-store" if args[0] == ACME_TENANT_ID else None
        customer_id, tenant_id = args
        return self.phone_by_customer.get((tenant_id, customer_id))


def look_up(
    order_id: str, customer_id: UUID | None, store_phone=ALICE_PHONE, tenant_id=ACME_TENANT_ID
) -> dict:
    """Ask for an order while the store holds one order (ORD-1001) placed with `store_phone`."""
    store = InMemoryCommerceProvider()
    store.add_order(
        "acme-store",
        {
            "order_id": "ORD-1001",
            "customer_phone": store_phone,
            "status": "shipped",
            "eta": "2026-12-01",
            "items": [{"name": "Phone Charger", "quantity": 1}],
            "carrier": "UPS",
            "tracking_number": "TRACK-9",
        },
    )
    context = ToolContext(
        database=FakeDatabase(),
        settings=Settings(commerce_provider="memory"),
        tenant_id=tenant_id,
        call_id=None,
        customer_id=customer_id,
        agent_config_id=None,
        correlation_id=None,
    )
    return asyncio.run(LookupOrderTool(store).run(context, {"order_id": order_id}))


def test_caller_hears_about_their_own_order():
    result = look_up("1001", ALICE_ID)
    assert result == {
        "found": True,
        "order_id": "ORD-1001",
        "status": "shipped",
        "estimated_delivery": "2026-12-01",
        "items": ["1 x Phone Charger"],
        "carrier": "UPS",
        "tracking_number": "TRACK-9",
    }


def test_phone_formatting_in_the_store_does_not_hide_the_order():
    assert look_up("1001", ALICE_ID, store_phone="+1 (555) 000-0001")["found"] is True


@pytest.mark.parametrize("customer_id", [BOB_ID, None, UUID(int=9)])
def test_someone_elses_order_sounds_exactly_like_a_missing_one(customer_id):
    """A different answer would confirm that the order number exists."""
    refused = look_up("1001", customer_id)
    missing = look_up("9999", customer_id)

    assert refused == {
        "found": False,
        "message": "I could not find order ORD-1001. Please check the number.",
    }
    assert missing["message"].replace("ORD-9999", "ORD-1001") == refused["message"]


@pytest.mark.parametrize("store_phone", [None, "", "unknown"])
def test_order_without_a_usable_phone_is_not_read_out(store_phone):
    assert look_up("1001", ALICE_ID, store_phone=store_phone)["found"] is False


def test_customer_of_another_tenant_gets_nothing():
    assert look_up("1001", ALICE_ID, tenant_id=GLOBEX_TENANT_ID)["found"] is False


def test_order_id_is_required():
    with pytest.raises(ToolArgumentError):
        look_up("", ALICE_ID)


@pytest.mark.parametrize(
    "spoken",
    [
        "1001",
        "#1001",
        " #ord-1001 ",
        "ORD-1001",
        "ord1001",
        "ORD 1001",
        "order 1001",
        "Order #1001",
        "order number 1001",
        "1 0 0 1",
        "ORD - 1 0 0 1",
    ],
)
def test_spoken_order_numbers_are_understood(spoken):
    assert normalize_order_id(spoken) == "ORD-1001"


@pytest.mark.parametrize("other_format", ["GX-1001", "ORD-1001-B", "1001A", "ORDER", "10-01", "SO/1001"])
def test_unknown_formats_are_left_alone(other_format):
    assert normalize_order_id(other_format) == other_format
