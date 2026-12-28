"""Late reports enrich artifacts and dashboard summary only; local Postgres required except pure cases."""

import asyncio
import importlib
import logging
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.post_call_processor.consumer import PostCallProcessorConsumer
from shared.config import Settings, get_settings
from shared.database.connection import Database
from shared.events import DomainEvent

ENRICHED = "call.report.enriched"
ARTIFACTS = "post_call.artifacts_requested"
INVALID = "call.report.enriched without a valid call_report_id"
UNKNOWN = "call.report.enriched for unknown call or report"


def late_module():
    return importlib.import_module("services.post_call_processor.late_report")


def counters():
    from services.post_call_processor.metrics import POST_CALL_LATE_REPORTS

    return {
        result: POST_CALL_LATE_REPORTS.labels(result)._value.get()
        for result in late_module().LATE_REPORT_RESULTS
    }


class SavepointDatabase:
    """Keep consumer commits within the fixture's outer rollback."""

    def __init__(self, connection):
        self.connection = connection

    @asynccontextmanager
    async def transaction(self):
        async with self.connection.transaction():
            yield self.connection

    async def fetchval(self, *args):
        return await self.connection.fetchval(*args)


class Scenario:
    """Isolated tenant/call/report state with no committed business fixtures."""

    def __init__(self, connection):
        self.connection = connection
        self.tenant, self.other, self.call, self.report = [uuid4() for _ in range(4)]
        self.consumer = PostCallProcessorConsumer(
            SavepointDatabase(connection),
            None,
            Settings(_env_file=None, service_name="post-call-processor", crm_provider="memory"),
        )

    async def setup(self):
        for tenant in (self.tenant, self.other):
            await self.connection.execute(
                "INSERT INTO tenants(id,name,slug) VALUES($1,'T15',$2)", tenant, f"t15-{tenant}"
            )
        await self.connection.execute(
            """INSERT INTO calls(id,tenant_id,direction,status,summary,transcript,recording_url,post_processed_at,intent,resolution_status,duration_seconds)
               VALUES($1,$2,'inbound','finalized','Generated','User: hello','http://voice-simulator/late.wav',now(),'other','resolved',42)""",
            self.call,
            self.tenant,
        )
        await self.connection.execute(
            "INSERT INTO call_reports(id,tenant_id,call_id,summary) VALUES($1,$2,$3,'Order late')",
            self.report,
            self.tenant,
            self.call,
        )

    def event(self, **updates):
        fields = dict(
            event_type=ENRICHED,
            source_service="test",
            tenant_id=str(self.tenant),
            call_id=str(self.call),
            payload={"call_report_id": str(self.report), "summary_present": True, "recording_present": True},
        )
        fields.update(updates)
        return DomainEvent(**fields)

    async def stored(self):
        return dict(
            await self.connection.fetchrow(
                "SELECT * FROM calls WHERE tenant_id=$1 AND id=$2", self.tenant, self.call
            )
        )

    async def events(self):
        rows = await self.connection.fetch(
            "SELECT envelope FROM outbox_events WHERE tenant_id=$1 ORDER BY created_at,event_id", self.tenant
        )
        return [row["envelope"] for row in rows]

    async def artifact(self, kind):
        await self.connection.execute(
            "INSERT INTO call_artifacts(tenant_id,call_id,kind,storage_key,content_type,size_bytes) VALUES($1,$2,$3,$4,'application/json',2)",
            self.tenant,
            self.call,
            kind,
            f"tenants/{self.tenant}/calls/{self.call}/{kind}",
        )

    async def report_summary(self, summary):
        await self.connection.execute(
            "UPDATE call_reports SET summary=$3 WHERE tenant_id=$1 AND id=$2",
            self.tenant,
            self.report,
            summary,
        )

    async def no_recording(self):
        await self.connection.execute(
            "UPDATE calls SET recording_url=NULL WHERE tenant_id=$1 AND id=$2", self.tenant, self.call
        )

    async def messages(self):
        for position in range(2):
            await self.connection.execute(
                "INSERT INTO call_messages(tenant_id,call_id,position,role,content) VALUES($1,$2,$3,'user','hello')",
                self.tenant,
                self.call,
                position,
            )

    async def rejected(self, event, message):
        before = await self.stored()
        counts = counters()
        with pytest.raises(ValueError) as error:
            await self.consumer._handle_once(event)
        assert type(error.value) is ValueError
        assert str(error.value) == message
        assert await self.events() == []
        assert await self.stored() == before
        assert not await self.connection.fetchval(
            "SELECT EXISTS(SELECT 1 FROM processed_events WHERE event_id=$1)", event.event_id
        )
        assert counters() == counts


def database_case(function):
    def run(caplog):
        async def scenario():
            database = Database(get_settings().database_url, min_size=1, max_size=1)
            try:
                await asyncio.wait_for(database.connect(), 4)
            except (OSError, asyncpg.PostgresError, asyncio.TimeoutError):
                pytest.skip("Postgres unavailable")
            try:
                async with database.pool.acquire() as connection:
                    async with connection.transaction():
                        # Roll back explicitly even after a passing test.
                        savepoint = connection.transaction()
                        await savepoint.start()
                        try:
                            case = Scenario(connection)
                            await case.setup()
                            await function(case, caplog)
                        finally:
                            await savepoint.rollback()
            finally:
                await database.close()

        asyncio.run(scenario())

    run.__name__ = function.__name__
    return run


def test_tp01_summary_registration_requires_finished_analysis_and_distinct_nonblank_text():
    helper = late_module().summary_to_register
    for processed, current, report, expected in [
        (True, "No conversation was recorded for this call.", "  Order late  ", "Order late"),
        (True, "Order late ", "Order late", None),
        (True, "x", "   ", None),
        (True, "x", None, None),
        (False, None, "Order late", None),
        (True, None, "Order late", "Order late"),
    ]:
        assert helper(processed, current, report) == expected


def test_tp02_result_names_cover_all_combinations():
    helper = late_module().late_report_result
    assert [helper(a, b) for a, b in [(True, True), (True, False), (False, True), (False, False)]] == [
        "both",
        "artifacts_requested",
        "summary_registered",
        "nothing_to_do",
    ]


def test_tp03_enriched_dispatch_has_no_network_preparer():
    consumer = PostCallProcessorConsumer(None, None, Settings(_env_file=None, crm_provider="memory"))
    event = DomainEvent(
        event_type=ENRICHED, source_service="test", tenant_id=str(uuid4()), call_id=str(uuid4())
    )
    assert ENRICHED in consumer.interested_event_types
    assert ENRICHED in consumer.handlers
    assert ENRICHED not in consumer.preparers
    assert asyncio.run(consumer.prepare(event)) is None


@database_case
async def test_tp04_late_report_updates_only_summary_and_requests_artifacts(s, caplog):
    before, counts = await s.stored(), counters()
    await s.messages()
    event = s.event()
    with caplog.at_level(logging.INFO):
        assert await s.consumer._handle_once(event) == "success"
    events = await s.events()
    assert len(events) == 1 and events[0]["event_type"] == ARTIFACTS
    assert events[0]["causation_id"] == event.event_id
    assert events[0]["payload"] == {"recording_url": before["recording_url"], "has_transcript": True}
    after = await s.stored()
    assert after["summary"] == "Order late"
    assert {k: v for k, v in after.items() if k not in ("summary", "updated_at")} == {
        k: v for k, v in before.items() if k not in ("summary", "updated_at")
    }
    assert counters()["both"] == counts["both"] + 1
    records = [r for r in caplog.records if getattr(r, "result", None) == "both"]
    assert len(records) == 1
    record = records[0]
    assert str(record.tenant_id) == str(s.tenant) and str(record.call_id) == str(s.call)
    assert str(record.call_report_id) == str(s.report)
    assert record.summary_present is True and record.recording_present is True
    assert "Order late" not in caplog.text and "User: hello" not in caplog.text


@database_case
async def test_tp05_failed_call_never_rebills_or_repeats_followups(s, caplog):
    await s.connection.execute(
        "UPDATE calls SET status='failed',duration_seconds=NULL WHERE tenant_id=$1 AND id=$2",
        s.tenant,
        s.call,
    )
    counts = counters()
    assert (
        await s.consumer._handle_once(
            s.event(payload={"call_report_id": str(s.report), "previous_status": "failed"})
        )
        == "success"
    )
    assert [e["event_type"] for e in await s.events()] == [ARTIFACTS]
    assert (await s.stored())["duration_seconds"] is None
    assert (await s.stored())["summary"] == "Order late"
    assert counters()["both"] == counts["both"] + 1


@database_case
async def test_tp06_transcript_only_and_blank_summary(s, caplog):
    await s.no_recording()
    await s.report_summary("   ")
    counts = counters()
    await s.consumer._handle_once(s.event())
    assert [e["payload"] for e in await s.events()] == [{"recording_url": None, "has_transcript": True}]
    assert (await s.stored())["summary"] == "Generated"
    assert counters()["artifacts_requested"] == counts["artifacts_requested"] + 1


@database_case
async def test_tp07_matching_trimmed_summary_is_noop(s, caplog):
    await s.connection.execute(
        "UPDATE calls SET summary='Order late' WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
    )
    await s.report_summary(" Order late ")
    await s.artifact("transcript")
    await s.artifact("recording")
    before, counts = await s.stored(), counters()
    await s.consumer._handle_once(s.event())
    assert await s.stored() == before and await s.events() == []
    assert counters()["nothing_to_do"] == counts["nothing_to_do"] + 1


@database_case
async def test_tp08_before_analysis_summary_is_left_untouched(s, caplog):
    await s.connection.execute(
        "UPDATE calls SET post_processed_at=NULL,summary='Order late' WHERE tenant_id=$1 AND id=$2",
        s.tenant,
        s.call,
    )
    before = await s.stored()
    await s.consumer._handle_once(s.event())
    assert await s.stored() == before
    assert [e["event_type"] for e in await s.events()] == [ARTIFACTS]


@database_case
async def test_tp09_existing_artifacts_allow_summary_only(s, caplog):
    await s.artifact("transcript")
    await s.artifact("recording")
    counts = counters()
    await s.consumer._handle_once(s.event())
    assert await s.events() == [] and (await s.stored())["summary"] == "Order late"
    assert counters()["summary_registered"] == counts["summary_registered"] + 1


@database_case
async def test_tp10_either_missing_kind_requests_artifacts(s, caplog):
    for existing in ("recording", "transcript"):
        async with s.connection.transaction():
            await s.connection.execute(
                "DELETE FROM call_artifacts WHERE tenant_id=$1 AND call_id=$2", s.tenant, s.call
            )
            await s.artifact(existing)
            count = len(await s.events())
            await s.consumer._handle_once(s.event())
            assert len(await s.events()) == count + 1
            assert (await s.events())[-1]["event_type"] == ARTIFACTS


@database_case
async def test_tp11_duplicate_and_new_id_replay_retry_only_missing_artifacts(s, caplog):
    event = s.event()
    assert await s.consumer._handle_once(event) == "success"
    counts = counters()
    assert await s.consumer._handle_once(event) == "duplicate"
    assert len(await s.events()) == 1 and counters() == counts
    await s.artifact("transcript")
    await s.consumer._handle_once(s.event())
    assert (
        len(await s.events()) == 2 and counters()["artifacts_requested"] == counts["artifacts_requested"] + 1
    )
    await s.artifact("recording")
    before, counts = await s.stored(), counters()
    await s.consumer._handle_once(s.event())
    assert len(await s.events()) == 2 and await s.stored() == before
    assert counters()["nothing_to_do"] == counts["nothing_to_do"] + 1


@database_case
async def test_tp12_wrong_tenant_call_or_report_is_rejected(s, caplog):
    await s.rejected(s.event(tenant_id=str(s.other)), UNKNOWN)
    other_call = uuid4()
    await s.connection.execute(
        "INSERT INTO calls(id,tenant_id,direction,status,summary) VALUES($1,$2,'inbound','finalized','Other')",
        other_call,
        s.other,
    )
    await s.rejected(s.event(tenant_id=str(s.other), call_id=str(other_call)), UNKNOWN)
    assert (
        await s.connection.fetchval(
            "SELECT summary FROM calls WHERE tenant_id=$1 AND id=$2", s.other, other_call
        )
        == "Other"
    )


@database_case
async def test_tp13_same_tenant_different_call_report_is_rejected(s, caplog):
    another = uuid4()
    await s.connection.execute(
        "INSERT INTO calls(id,tenant_id,direction,status) VALUES($1,$2,'inbound','finalized')",
        another,
        s.tenant,
    )
    await s.rejected(s.event(call_id=str(another)), UNKNOWN)


@database_case
async def test_tp14_invalid_report_id_is_value_error_and_rolls_back(s, caplog):
    for payload in ({}, {"call_report_id": "not-a-uuid"}):
        await s.rejected(s.event(payload=payload), INVALID)


@database_case
async def test_tp17_empty_report_does_nothing(s, caplog):
    await s.no_recording()
    await s.connection.execute(
        "UPDATE calls SET transcript=NULL WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
    )
    await s.report_summary(" ")
    before, counts = await s.stored(), counters()
    assert await s.consumer._handle_once(s.event()) == "success"
    assert await s.stored() == before and await s.events() == []
    assert counters()["nothing_to_do"] == counts["nothing_to_do"] + 1


@database_case
async def test_tp18_message_lines_are_a_transcript(s, caplog):
    await s.connection.execute(
        "UPDATE calls SET transcript=NULL WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
    )
    await s.no_recording()
    await s.messages()
    await s.consumer._handle_once(s.event())
    assert [e["payload"] for e in await s.events()] == [{"recording_url": None, "has_transcript": True}]


@database_case
async def test_tp19_missing_call_id_warns_without_enrichment(s, caplog):
    counts, before = counters(), await s.stored()
    with caplog.at_level(logging.WARNING):
        assert await s.consumer._handle_once(s.event(call_id=None)) == "success"
    assert await s.events() == [] and await s.stored() == before and counters() == counts
    assert "without call_id or tenant_id" in caplog.text


@database_case
async def test_tp20_recording_only_requests_no_transcript(s, caplog):
    await s.connection.execute(
        "UPDATE calls SET transcript=NULL WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
    )
    await s.report_summary(None)
    await s.consumer._handle_once(s.event())
    assert [e["payload"] for e in await s.events()] == [
        {"recording_url": "http://voice-simulator/late.wav", "has_transcript": False}
    ]
    assert (await s.stored())["summary"] == "Generated"


@database_case
async def test_tp21_database_material_controls_enrichment_while_flags_are_logged(s, caplog):
    with caplog.at_level(logging.INFO):
        await s.consumer._handle_once(
            s.event(
                payload={
                    "call_report_id": str(s.report),
                    "summary_present": False,
                    "recording_present": False,
                }
            )
        )
    assert len(await s.events()) == 1 and (await s.stored())["summary"] == "Order late"
    records = [record for record in caplog.records if getattr(record, "result", None) == "both"]
    assert len(records) == 1
    assert records[0].summary_present is False and records[0].recording_present is False


@database_case
async def test_tp22_failure_rolls_back_artifacts_summary_and_claim_then_retries(s, caplog):
    from services.post_call_processor import repository
    from unittest.mock import patch

    async def unavailable(*args):
        raise RuntimeError("database write unavailable")

    event, before = s.event(), await s.stored()
    with patch.object(repository, "replace_call_summary", unavailable):
        with pytest.raises(RuntimeError, match="database write unavailable"):
            await s.consumer._handle_once(event)
    assert await s.events() == [] and await s.stored() == before
    assert not await s.connection.fetchval(
        "SELECT EXISTS(SELECT 1 FROM processed_events WHERE event_id=$1)", event.event_id
    )
    assert await s.consumer._handle_once(event) == "success"
    assert len(await s.events()) == 1 and (await s.stored())["summary"] == "Order late"


async def link_customer(s):
    """Give the call a known customer, so its conversation may be remembered."""
    customer_id = await s.connection.fetchval(
        "INSERT INTO customers(tenant_id,full_name,phone_number) VALUES($1,'Late',$2) RETURNING id",
        s.tenant,
        "+1" + str(uuid4().int)[:10],
    )
    await s.connection.execute(
        "UPDATE calls SET customer_id=$3 WHERE tenant_id=$1 AND id=$2", s.tenant, s.call, customer_id
    )
    return customer_id


async def memories(s):
    rows = await s.connection.fetch(
        "SELECT content, source_key, embedding::text AS vector, embedding_model, customer_id "
        "FROM customer_memories WHERE tenant_id=$1",
        s.tenant,
    )
    return [dict(row) for row in rows]


@database_case
async def test_late_summary_replaces_memory_text_and_drops_the_old_vector(s, caplog):
    customer_id = await link_customer(s)
    await s.connection.execute(
        """INSERT INTO customer_memories(tenant_id,customer_id,kind,content,source_key,embedding,embedding_model)
           VALUES($1,$2,'call_summary','Generated',$3,array_fill(0.1::real, ARRAY[384])::vector,'hashing-384')""",
        s.tenant,
        customer_id,
        f"call:{s.call}",
    )
    await s.report_summary("Order late, call back on +15551234567")

    await s.consumer._handle_once(s.event())
    await s.consumer._handle_once(s.event())  # a replay with a new event id changes nothing

    assert await memories(s) == [
        {
            "content": "Order late, call back on +1555***4567",
            "source_key": f"call:{s.call}",
            "vector": None,
            "embedding_model": None,
            "customer_id": customer_id,
        }
    ]


@database_case
async def test_late_report_creates_the_memory_when_the_call_first_looked_empty(s, caplog):
    customer_id = await link_customer(s)
    await s.consumer._handle_once(s.event())
    assert [(m["content"], m["customer_id"]) for m in await memories(s)] == [("Order late", customer_id)]


@database_case
async def test_late_report_of_a_failed_or_anonymous_call_is_not_remembered(s, caplog):
    await s.consumer._handle_once(s.event())
    assert await memories(s) == []  # nobody to remember it for
    await link_customer(s)
    await s.connection.execute(
        "UPDATE calls SET status='failed', summary='Generated' WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
    )
    await s.consumer._handle_once(s.event())
    assert await memories(s) == []
