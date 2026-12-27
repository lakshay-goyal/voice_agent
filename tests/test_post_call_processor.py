"""
Tests for the whole post-call workflow of one call (no Docker).

`FakeConnection` answers the few SQL statements the processor runs and records
every write, so we can check the call row update and the events saved in the
outbox. The real repository, outbox and scheduling-interface code is used.
"""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncio
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from services.post_call_processor.analysis.keyword_analyzer import KeywordCallAnalyzer
from services.post_call_processor.processor import PostCallProcessor
from shared.config import Settings
from shared.events import DomainEvent, EventType

TENANT_ID = "00000000-0000-0000-0000-000000000001"


class FakeConnection:
    """Pretends to be an asyncpg connection inside the consumer's transaction."""

    def __init__(
        self, call_row: dict, messages: list[dict], tools: list[dict], store_id: str | None = "acme-store"
    ):
        self.call_row = call_row
        self.messages = messages
        self.tools = tools
        self.store_id = store_id
        self.outbox_events: list[dict] = []
        self.call_updates: list[tuple] = []
        self.call_jobs: list[tuple] = []
        self.memories: list[tuple] = []

    async def fetchrow(self, sql: str, *args):
        if "FROM calls" in sql:
            return self.call_row
        if "INSERT INTO call_jobs" in sql:
            self.call_jobs.append(args)
            return {"id": uuid4(), "scheduled_at": datetime.now(timezone.utc)}
        if "INSERT INTO customer_memories" in sql:
            self.memories.append(args)
            return {"id": uuid4()}
        raise AssertionError(f"unexpected fetchrow: {sql}")

    async def fetch(self, sql: str, *args):
        if "FROM call_messages" in sql:
            return self.messages
        if "FROM tool_invocations" in sql:
            return self.tools
        raise AssertionError(f"unexpected fetch: {sql}")

    async def fetchval(self, sql: str, *args):
        if "tenant_integrations" in sql:
            return self.store_id
        if "alert_email" in sql:
            return None
        if "INSERT INTO call_artifacts" in sql:
            return uuid4()
        if "FROM call_artifacts" in sql:
            return None
        raise AssertionError(f"unexpected fetchval: {sql}")

    async def execute(self, sql: str, *args):
        if "INSERT INTO outbox_events" in sql:
            self.outbox_events.append(args[3])  # the envelope
        elif "UPDATE calls" in sql:
            self.call_updates.append(args)
        else:
            raise AssertionError(f"unexpected execute: {sql}")

    def events_of_type(self, event_type: str) -> list[dict]:
        return [envelope for envelope in self.outbox_events if envelope["event_type"] == event_type]


def call_row(**overrides) -> dict:
    row = {
        "id": UUID("00000000-0000-0000-0000-00000000c001"),
        "status": "finalized",
        "ended_reason": "customer-ended-call",
        "duration_seconds": 60,
        "summary": None,
        "transcript": "AI: Hi\nUser: I have a problem",
        "recording_url": None,
        "agent_config_id": None,
        "customer_id": uuid4(),
        "customer_name": "Alice",
        "customer_email": "alice@example.com",
        "customer_phone": "+15550000001",
        "customer_phone_number": "+15550000001",
        "customer_do_not_call": False,
        "customer_consent_status": "granted",
        "call_job_reason": None,
        "post_processed_at": None,
        "direction": "inbound",
        "call_job_redial_number": None,
        "ended_at": None,
    }
    row.update(overrides)
    return row


def finalized_event(outcome: str = "completed") -> DomainEvent:
    return DomainEvent(
        event_type=EventType.CALL_FINALIZED,
        source_service="call-lifecycle",
        tenant_id=TENANT_ID,
        call_id="00000000-0000-0000-0000-00000000c001",
        payload={"outcome": outcome},
    )


class CountingAnalyzer(KeywordCallAnalyzer):
    def __init__(self):
        self.count = 0

    async def analyze(self, facts):
        self.count += 1
        return await super().analyze(facts)


def make_processor(database, analyzer=None):
    return PostCallProcessor(
        database,
        Settings(service_name="post-call-processor", post_call_callback_delay_seconds=60),
        analyzer or KeywordCallAnalyzer(),
    )


async def analyze(connection, outcome="completed"):
    processor = make_processor(connection)
    event = finalized_event(outcome).model_copy(update={"event_type": "post_call.analysis_requested"})
    prepared = await processor.prepare(event)
    await processor.handle_prepared(event, connection, prepared)
    return connection.events_of_type(EventType.CALL_POST_PROCESSED)[0]["payload"]


def test_tp06_unresolved_call_requests_callback_crm_and_summary():
    connection = FakeConnection(
        call_row(), [{"role": "user", "content": "That doesn't solve it.", "spoken_at": None}], []
    )
    result = asyncio.run(analyze(connection))
    assert connection.call_updates[0][3] == "callback_scheduled"
    assert len(connection.call_jobs) == 1
    assert len(connection.events_of_type(EventType.CALL_JOB_SCHEDULED)) == 1
    crm = connection.events_of_type("post_call.crm_update_requested")[0]["payload"]
    assert crm["customer_id"] == str(connection.call_row["customer_id"])
    assert crm["resolution_status"] == "callback_scheduled"
    assert crm["summary"] == result["summary"]
    assert (
        connection.events_of_type(EventType.NOTIFICATION_REQUESTED)[0]["payload"]["template"]
        == "call_summary"
    )
    assert result["crm_update_requested"] is True
    assert "crm_updated" not in result
    assert connection.events_of_type(EventType.ARTIFACT_STORED) == []


def test_tp07_failed_call_alerts_without_callback():
    connection = FakeConnection(
        call_row(ended_reason="customer-did-not-answer", transcript=None, customer_id=None), [], []
    )
    result = asyncio.run(analyze(connection, "failed"))
    assert connection.call_jobs == []
    assert (
        connection.events_of_type(EventType.NOTIFICATION_REQUESTED)[0]["payload"]["template"]
        == "call_failed_alert"
    )
    assert result["resolution_status"] == "failed"
    assert result["crm_update_requested"] is False


def test_tp08_callback_booked_by_tool_not_booked_again():
    connection = FakeConnection(
        call_row(summary="Customer wants a call tomorrow."),
        [{"role": "user", "content": "Still not working, call me back"}],
        [{"tool_name": "schedule_callback", "status": "succeeded"}],
    )
    result = asyncio.run(analyze(connection))
    assert connection.call_jobs == []
    assert result["resolution_status"] == "callback_scheduled"
    assert result["summary"] == "Customer wants a call tomorrow."


@pytest.mark.parametrize("redial,expected_alerts", [(0, 0), (2, 1)])
def test_tp09_only_last_no_answer_redial_alerts(redial, expected_alerts):
    connection = FakeConnection(
        call_row(
            ended_reason="customer-did-not-answer",
            transcript=None,
            direction="outbound",
            call_job_redial_number=redial,
        ),
        [],
        [],
    )
    asyncio.run(analyze(connection, "failed"))
    assert len(connection.events_of_type(EventType.NOTIFICATION_REQUESTED)) == expected_alerts


def test_tp10_analysis_commit_rechecks_processed_marker():
    from services.post_call_processor.processor import PreparedAnalysis
    from services.post_call_processor.analysis.base import CallAnalysis

    connection = FakeConnection(call_row(post_processed_at=datetime.now(timezone.utc)), [], [])
    asyncio.run(
        make_processor(connection).handle_prepared(
            finalized_event(), connection, PreparedAnalysis(CallAnalysis("refund", "unresolved", "S", True))
        )
    )
    assert connection.outbox_events == []
    assert connection.call_updates == []


def test_tp11_processed_call_never_invokes_analyzer():
    connection = FakeConnection(call_row(post_processed_at=datetime.now(timezone.utc)), [], [])
    analyzer = CountingAnalyzer()
    prepared = asyncio.run(make_processor(connection, analyzer).prepare(finalized_event()))
    assert prepared.analysis is None
    assert analyzer.count == 0


@pytest.mark.parametrize(
    "overrides,store,result",
    [
        ({"customer_id": None}, "store", "skipped_no_customer"),
        ({"customer_phone": None, "customer_phone_number": None}, "store", "skipped_no_customer"),
        ({}, None, "skipped_no_store"),
    ],
)
def test_tp12_crm_inapplicable_emits_no_request(overrides, store, result):
    from services.post_call_processor.metrics import POST_CALL_CRM_UPDATES

    connection = FakeConnection(call_row(**overrides), [], [], store)
    metric = POST_CALL_CRM_UPDATES.labels(result)._value
    before = metric.get()
    payload = asyncio.run(analyze(connection))
    assert payload["crm_update_requested"] is False
    assert connection.events_of_type("post_call.crm_update_requested") == []
    assert metric.get() == before + 1


@pytest.mark.parametrize("change", ["consent", "tool"])
def test_tp38_commit_uses_current_consent_and_callback_tools(change):
    async def scenario():
        connection = FakeConnection(
            call_row(), [{"role": "user", "content": "Still not working, call me back"}], []
        )
        processor = make_processor(connection)
        event = finalized_event()
        prepared = await processor.prepare(event)
        assert prepared.analysis.needs_callback
        if change == "consent":
            connection.call_row["customer_consent_status"] = "revoked"
        else:
            connection.tools.append({"tool_name": "schedule_callback", "status": "succeeded"})
        await processor.handle_prepared(event, connection, prepared)
        assert connection.call_jobs == []
        assert len(connection.call_updates) == 1
        assert len(connection.events_of_type(EventType.CALL_POST_PROCESSED)) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "overrides,outcome,messages,remembered",
    [
        ({}, "completed", [("user", "Where is my order?")], True),
        ({}, "transferred", [("user", "I want a human")], True),
        ({"customer_id": None}, "completed", [("user", "Where is my order?")], False),
        ({}, "failed", [("user", "Hello?")], False),
        ({"ended_reason": "voicemail"}, "completed", [("user", "Leave a message after the tone")], False),
        ({"ended_reason": "customer-did-not-answer"}, "completed", [("user", "x")], False),
        ({}, "completed", [("assistant", "Hello, are you there?"), ("user", "  ")], False),
        ({"transcript": None}, "completed", [], False),
    ],
)
def test_only_a_real_conversation_of_a_known_customer_is_remembered(overrides, outcome, messages, remembered):
    rows = [{"role": role, "content": content} for role, content in messages]
    connection = FakeConnection(call_row(**overrides), rows, [])
    asyncio.run(analyze(connection, outcome))
    assert len(connection.memories) == (1 if remembered else 0)
