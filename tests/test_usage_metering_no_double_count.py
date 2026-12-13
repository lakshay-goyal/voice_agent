"""
Usage metering never counts the same thing twice (workflow steps 16-18 and 26-27).

    - tools are recorded per tool_invocation_id while the call runs
    - the final call consumption is only the talk time, never the tools again
    - a replayed call.finalized / tool.succeeded records nothing new

No database: a fake connection keeps usage rows in a dict with a UNIQUE source_key.
"""

import asyncio
from decimal import Decimal
from types import SimpleNamespace

from services.usage_metering.consumer import (
    UsageMeteringConsumer,
    tool_source_key,
    voice_source_key,
)
from shared.events import DomainEvent, EventType
from shared.tenancy import DEFAULT_TENANT_ID

CALL_ID = "33333333-3333-3333-3333-333333333333"


class FakeUsageConnection:
    """usage_records with ON CONFLICT (source_key) DO NOTHING, plus the outbox."""

    def __init__(self):
        self.usage_by_source_key: dict[str, tuple] = {}
        self.outbox_event_types: list[str] = []

    async def fetch(self, query: str, *args):
        assert "FROM rate_cards" in query
        return []  # no stored rate card -> settings fallback

    async def fetchval(self, query: str, *args):
        assert "INSERT INTO usage_records" in query
        source_key = args[-1]
        if source_key in self.usage_by_source_key:
            return None
        self.usage_by_source_key[source_key] = args
        return len(self.usage_by_source_key)

    async def execute(self, query: str, *args):
        assert "INSERT INTO outbox_events" in query
        self.outbox_event_types.append(args[1])
        return "INSERT 0 1"


def build_consumer() -> UsageMeteringConsumer:
    settings = SimpleNamespace(
        service_name="usage-metering",
        price_per_voice_minute=0.06,
        price_per_tool_call=0.01,
        billing_currency="USD",
    )
    return UsageMeteringConsumer(database=None, event_bus=None, settings=settings)


def tool_succeeded(tool_invocation_id: str) -> DomainEvent:
    return DomainEvent(
        event_type=EventType.TOOL_SUCCEEDED,
        tenant_id=DEFAULT_TENANT_ID,
        call_id=CALL_ID,
        tool_invocation_id=tool_invocation_id,
        payload={"tool_name": "lookup_order"},
    )


def call_finalized() -> DomainEvent:
    return DomainEvent(
        event_type=EventType.CALL_FINALIZED,
        tenant_id=DEFAULT_TENANT_ID,
        call_id=CALL_ID,
        payload={"duration_seconds": 60, "tool_call_count": 2, "outcome": "completed"},
    )


def test_voice_and_tool_usage_use_different_source_keys():
    assert voice_source_key("x") == "voice:x"
    assert tool_source_key("x") == "tool:x"
    assert voice_source_key("x") != tool_source_key("x")


def test_tools_during_the_call_and_final_call_usage_are_each_counted_once():
    consumer = build_consumer()
    connection = FakeUsageConnection()
    events = [
        tool_succeeded("tool-1"),
        tool_succeeded("tool-2"),
        tool_succeeded("tool-1"),  # redelivered
        call_finalized(),
        call_finalized(),  # replayed
    ]
    for event in events:
        asyncio.run(consumer.handle_event(event, connection))

    assert set(connection.usage_by_source_key) == {"tool:tool-1", "tool:tool-2", f"voice:{CALL_ID}"}
    assert connection.outbox_event_types == [EventType.USAGE_RECORDED] * 3

    # The final call usage is talk time only: 60 seconds at 0.06/min = 0.06, no tool cost added on top.
    voice_row = connection.usage_by_source_key[f"voice:{CALL_ID}"]
    usage_type, quantity, total_cost = voice_row[2], voice_row[3], voice_row[6]
    assert usage_type == "voice_seconds"
    assert quantity == Decimal(60)
    assert total_cost == Decimal("0.060000")
