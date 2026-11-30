"""
billing.usage.accrued (workflow steps 19-21 and 28): billing adds rated usage to
the open invoice and emits the event in the SAME transaction, once per new line.

No database: a fake connection answers the three billing queries and records SQL.
"""

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from services.billing.accrual import build_usage_accrued_payload
from services.billing.consumer import BillingConsumer
from services.billing.schemas import RatedUsagePayload
from shared.events import DomainEvent, EventType
from shared.tenancy import DEFAULT_TENANT_ID

INVOICE_ID = "11111111-1111-1111-1111-111111111111"
PERIOD_START = datetime(2026, 11, 1, tzinfo=timezone.utc)
PERIOD_END = datetime(2026, 12, 1, tzinfo=timezone.utc)

USAGE_PAYLOAD = {
    "usage_record_id": 42,
    "source_key": "tool:abc",
    "usage_type": "tool_call",
    "quantity": "1",
    "unit": "call",
    "unit_cost": "0.010000",
    "total_cost": "0.010000",
    "currency": "USD",
    "rate_card_id": None,
}


def open_invoice_row(subtotal: str = "0.260000") -> dict:
    return {
        "id": INVOICE_ID,
        "currency": "USD",
        "subtotal": Decimal(subtotal),
        "period_start": PERIOD_START,
        "period_end": PERIOD_END,
    }


class FakeBillingConnection:
    """Answers line_item_exists / add_amount_to_open_invoice / insert_line_item and remembers every statement."""

    def __init__(self, already_billed: bool):
        self.already_billed = already_billed
        self.statements: list[str] = []
        self.outbox_events: list[dict] = []

    async def fetchval(self, query: str, *args):
        self.statements.append(query)
        if "SELECT 1 FROM billing_line_items" in query:
            return 1 if self.already_billed else None
        if "INSERT INTO billing_line_items" in query:
            return 7  # the new line id
        raise AssertionError(f"unexpected query: {query}")

    async def fetchrow(self, query: str, *args):
        self.statements.append(query)
        assert "INSERT INTO invoices" in query
        return open_invoice_row()

    async def execute(self, query: str, *args):
        self.statements.append(query)
        if "INSERT INTO outbox_events" in query:
            self.outbox_events.append(args[3])
        return "INSERT 0 1"


def build_consumer() -> BillingConsumer:
    # Skip __init__ on purpose: it builds a payment provider we do not need here.
    consumer = BillingConsumer.__new__(BillingConsumer)
    consumer.settings = SimpleNamespace(service_name="billing")
    return consumer


def usage_recorded_event() -> DomainEvent:
    return DomainEvent(
        event_type=EventType.USAGE_RECORDED,
        tenant_id=DEFAULT_TENANT_ID,
        call_id="22222222-2222-2222-2222-222222222222",
        source_service="usage-metering",
        payload=USAGE_PAYLOAD,
    )


def test_payload_matches_the_contract_with_decimal_strings():
    payload = build_usage_accrued_payload(open_invoice_row(), RatedUsagePayload.model_validate(USAGE_PAYLOAD))

    assert payload == {
        "invoice_id": INVOICE_ID,
        "usage_record_id": 42,
        "source_key": "tool:abc",
        "usage_type": "tool_call",
        "amount": "0.010000",
        "currency": "USD",
        "invoice_subtotal": "0.260000",
        "period_start": "2026-11-01T00:00:00+00:00",
        "period_end": "2026-12-01T00:00:00+00:00",
    }


def test_new_line_item_emits_billing_usage_accrued_once():
    connection = FakeBillingConnection(already_billed=False)
    event = usage_recorded_event()

    asyncio.run(build_consumer().handle_event(event, connection))

    assert len(connection.outbox_events) == 1
    accrued = connection.outbox_events[0]
    assert accrued["event_type"] == EventType.BILLING_USAGE_ACCRUED
    assert accrued["tenant_id"] == DEFAULT_TENANT_ID
    assert accrued["causation_id"] == event.event_id
    assert accrued["call_id"] == event.call_id
    assert accrued["payload"]["invoice_subtotal"] == "0.260000"
    # The event is written AFTER the line insert, on the same connection (same transaction).
    line_index = next(i for i, q in enumerate(connection.statements) if "INSERT INTO billing_line_items" in q)
    outbox_index = next(i for i, q in enumerate(connection.statements) if "INSERT INTO outbox_events" in q)
    assert line_index < outbox_index


def test_duplicate_usage_emits_nothing():
    connection = FakeBillingConnection(already_billed=True)

    asyncio.run(build_consumer().handle_event(usage_recorded_event(), connection))

    assert connection.outbox_events == []
    assert not any("INSERT INTO invoices" in query for query in connection.statements)
