"""
Tests for the whole post-call workflow of one call (no Docker).

`FakeConnection` answers the few SQL statements the processor runs and records
every write, so we can check the call row update and the events saved in the
outbox. The real repository, outbox and scheduling-interface code is used.
"""

import asyncio
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from services.post_call_processor.analysis.keyword_analyzer import KeywordCallAnalyzer
from services.post_call_processor.artifacts.archiver import CallArtifactArchiver
from services.post_call_processor.crm import CrmUnavailableError
from services.post_call_processor.crm.base import CallOutcomeRecord, CrmUpdater
from services.post_call_processor.crm.in_memory_updater import InMemoryCrmUpdater
from services.post_call_processor.processor import PostCallProcessor
from shared.config import Settings
from shared.events import DomainEvent, EventType
from shared.storage.local_provider import LocalStorageProvider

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

    async def fetchrow(self, sql: str, *args):
        if "FROM calls" in sql:
            return self.call_row
        if "INSERT INTO call_jobs" in sql:
            self.call_jobs.append(args)
            return {"id": uuid4(), "scheduled_at": datetime.now(timezone.utc)}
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


def make_processor(tmp_path, crm_updater: CrmUpdater | None = None) -> PostCallProcessor:
    settings = Settings(service_name="post-call-processor", post_call_callback_delay_seconds=60)
    archiver = CallArtifactArchiver(LocalStorageProvider(str(tmp_path)), settings.service_name)
    return PostCallProcessor(settings, archiver, KeywordCallAnalyzer(), crm_updater or InMemoryCrmUpdater())


def test_unresolved_call_gets_callback_crm_entry_and_summary(tmp_path):
    connection = FakeConnection(
        call_row(),
        messages=[{"role": "user", "content": "That doesn't solve it.", "spoken_at": None}],
        tools=[],
    )
    crm_updater = InMemoryCrmUpdater()
    asyncio.run(make_processor(tmp_path, crm_updater).process(finalized_event(), connection))

    # call row: intent + final resolution status (the callback changed it)
    _, _, intent, resolution_status, summary = connection.call_updates[0]
    assert resolution_status == "callback_scheduled"
    assert summary.startswith("The customer said:")

    # callback job booked through the scheduling interface, with our idempotency key
    assert len(connection.call_jobs) == 1
    assert "callback:00000000-0000-0000-0000-00000000c001" in connection.call_jobs[0]
    assert len(connection.events_of_type(EventType.CALL_JOB_SCHEDULED)) == 1

    # transcript stored + CRM updated + summary e-mail requested
    assert connection.events_of_type(EventType.ARTIFACT_STORED)[0]["payload"]["kind"] == "transcript"
    assert crm_updater.records_by_store["acme-store"]["00000000-0000-0000-0000-00000000c001"].intent == intent
    notification = connection.events_of_type(EventType.NOTIFICATION_REQUESTED)[0]
    assert notification["payload"]["template"] == "call_summary"

    post_processed = connection.events_of_type(EventType.CALL_POST_PROCESSED)[0]["payload"]
    assert post_processed["resolution_status"] == "callback_scheduled"
    assert post_processed["crm_updated"] is True
    assert post_processed["notification_requested"] is True
    assert post_processed["callback_call_job_id"]


def test_failed_call_alerts_support_and_books_no_callback(tmp_path):
    connection = FakeConnection(
        call_row(ended_reason="customer-did-not-answer", transcript=None, customer_id=None),
        messages=[],
        tools=[],
    )
    asyncio.run(make_processor(tmp_path).process(finalized_event("failed"), connection))

    assert connection.call_jobs == []
    assert connection.events_of_type(EventType.ARTIFACT_STORED) == []  # nothing was said, no transcript file
    assert (
        connection.events_of_type(EventType.NOTIFICATION_REQUESTED)[0]["payload"]["template"]
        == "call_failed_alert"
    )
    post_processed = connection.events_of_type(EventType.CALL_POST_PROCESSED)[0]["payload"]
    assert post_processed["resolution_status"] == "failed"
    assert post_processed["crm_updated"] is False
    assert post_processed["callback_call_job_id"] is None


def test_callback_booked_by_the_tool_is_not_booked_again(tmp_path):
    connection = FakeConnection(
        call_row(summary="Customer wants a call tomorrow."),
        messages=[{"role": "user", "content": "Still not working, call me back", "spoken_at": None}],
        tools=[{"tool_name": "schedule_callback", "status": "succeeded"}],
    )
    asyncio.run(make_processor(tmp_path).process(finalized_event(), connection))

    assert connection.call_jobs == []
    post_processed = connection.events_of_type(EventType.CALL_POST_PROCESSED)[0]["payload"]
    assert post_processed["resolution_status"] == "callback_scheduled"
    assert post_processed["summary"] == "Customer wants a call tomorrow."  # provider summary registered


def test_already_processed_call_is_skipped(tmp_path):
    connection = FakeConnection(call_row(post_processed_at=datetime.now(timezone.utc)), messages=[], tools=[])
    asyncio.run(make_processor(tmp_path).process(finalized_event(), connection))
    assert connection.outbox_events == []
    assert connection.call_updates == []


class BrokenCrmUpdater(CrmUpdater):
    async def record_call_outcome(self, tenant_id: str, store_id: str, record: CallOutcomeRecord) -> bool:
        raise CrmUnavailableError("down")


def test_crm_outage_raises_so_the_event_is_retried(tmp_path):
    connection = FakeConnection(call_row(), messages=[], tools=[])
    with pytest.raises(CrmUnavailableError):
        asyncio.run(make_processor(tmp_path, BrokenCrmUpdater()).process(finalized_event(), connection))
    # The base class rolls the transaction back; call.post_processed was never saved.
    assert connection.events_of_type(EventType.CALL_POST_PROCESSED) == []


def test_unanswered_call_that_will_be_redialed_does_not_alert_support(tmp_path):
    # Outbound reminder, nobody picked up, first attempt: the workflow engine redials by itself,
    # so support must not get a "please follow up" e-mail for every unanswered attempt.
    connection = FakeConnection(
        call_row(
            ended_reason="customer-did-not-answer",
            transcript=None,
            direction="outbound",
            call_job_redial_number=0,
        ),
        messages=[],
        tools=[],
    )
    asyncio.run(make_processor(tmp_path).process(finalized_event("failed"), connection))

    assert connection.events_of_type(EventType.NOTIFICATION_REQUESTED) == []
    assert (
        connection.events_of_type(EventType.CALL_POST_PROCESSED)[0]["payload"]["resolution_status"]
        == "failed"
    )


def test_last_unanswered_redial_alerts_support(tmp_path):
    # max_no_answer_redials defaults to 2: after redial #2 nobody dials again -> support is told.
    connection = FakeConnection(
        call_row(
            ended_reason="customer-did-not-answer",
            transcript=None,
            direction="outbound",
            call_job_redial_number=2,
        ),
        messages=[],
        tools=[],
    )
    asyncio.run(make_processor(tmp_path).process(finalized_event("failed"), connection))

    notification = connection.events_of_type(EventType.NOTIFICATION_REQUESTED)[0]
    assert notification["payload"]["template"] == "call_failed_alert"
