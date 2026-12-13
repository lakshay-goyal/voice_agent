"""
Live human-handoff heads-up (call.transfer_requested -> e-mail to support), no Docker.

Support must know WHILE the caller is being transferred, not only after the call ended.
"""

import asyncio

from services.post_call_processor.consumer import PostCallProcessorConsumer
from services.post_call_processor.handoff import parse_uuid_or_none, send_handoff_heads_up
from shared.config import Settings
from shared.events import DomainEvent, EventType

TENANT_ID = "00000000-0000-0000-0000-000000000001"
CALL_ID = "00000000-0000-0000-0000-00000000c001"
CUSTOMER_ID = "00000000-0000-0000-0000-0000000000a1"


class FakeConnection:
    def __init__(self, contact: dict | None, tenant_alert_email: str | None = None):
        self.contact = contact
        self.tenant_alert_email = tenant_alert_email
        self.contact_query_args: tuple = ()
        self.outbox_events: list[dict] = []

    async def fetchrow(self, sql: str, *args):
        assert "FROM calls" in sql and "FOR UPDATE" not in sql  # live call: read, never lock
        self.contact_query_args = args
        return self.contact

    async def fetchval(self, sql: str, *args):
        assert "alert_email" in sql
        return self.tenant_alert_email

    async def execute(self, sql: str, *args):
        assert "INSERT INTO outbox_events" in sql
        self.outbox_events.append(args[3])


def transfer_requested(customer_id: str | None = CUSTOMER_ID) -> DomainEvent:
    return DomainEvent(
        event_type=EventType.CALL_TRANSFER_REQUESTED,
        source_service="api",
        tenant_id=TENANT_ID,
        call_id=CALL_ID,
        payload={"transfer_id": "t-1", "reason": "wants a manager", "customer_id": customer_id},
    )


def settings() -> Settings:
    return Settings(service_name="post-call-processor", support_team_email="support@platform.example")


def test_transfer_request_sends_a_live_heads_up_to_support():
    connection = FakeConnection(
        {"customer_phone": None, "customer_name": "Carol", "customer_phone_number": "+15550001111"},
        tenant_alert_email="alerts@acme.example",
    )
    asyncio.run(send_handoff_heads_up(transfer_requested(), connection, settings()))

    assert len(connection.outbox_events) == 1
    notification = connection.outbox_events[0]
    assert notification["event_type"] == EventType.NOTIFICATION_REQUESTED
    assert notification["tenant_id"] == TENANT_ID
    payload = notification["payload"]
    assert payload["template"] == "human_handoff"
    assert payload["channel"] == "email"
    assert payload["recipient"] == "alerts@acme.example"
    assert (
        "Carol" in payload["body"]
        and "+15550001111" in payload["body"]
        and "wants a manager" in payload["body"]
    )
    # tenant + call from the envelope; the customer id from the payload as a real UUID
    assert connection.contact_query_args[0] == TENANT_ID
    assert str(connection.contact_query_args[2]) == CUSTOMER_ID


def test_unknown_call_still_alerts_the_platform_support_address():
    connection = FakeConnection(contact=None)
    asyncio.run(send_handoff_heads_up(transfer_requested(customer_id="not-a-uuid"), connection, settings()))

    payload = connection.outbox_events[0]["payload"]
    assert payload["recipient"] == "support@platform.example"
    assert connection.contact_query_args[2] is None  # a malformed id never reaches the SQL


def test_parse_uuid_or_none():
    assert str(parse_uuid_or_none(CUSTOMER_ID)) == CUSTOMER_ID
    assert parse_uuid_or_none("") is None
    assert parse_uuid_or_none(None) is None
    assert parse_uuid_or_none("nope") is None


def test_consumer_listens_to_transfer_requests():
    assert EventType.CALL_TRANSFER_REQUESTED in PostCallProcessorConsumer.interested_event_types
    assert EventType.CALL_FINALIZED in PostCallProcessorConsumer.interested_event_types
