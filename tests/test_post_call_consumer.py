"""Split event chains, retries, replay and tenancy against rolled-back Postgres; requires local Postgres."""

import asyncio
import importlib
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.post_call_processor import repository
from services.post_call_processor.analysis.keyword_analyzer import KeywordCallAnalyzer
from services.post_call_processor.artifacts.recording_downloader import (
    DownloadedRecording,
    RecordingDownloadError,
)
from services.post_call_processor.consumer import PostCallProcessorConsumer
from services.post_call_processor.metrics import POST_CALL_CRM_UPDATES, POST_CALL_RECORDING_DOWNLOADS
from shared.config import Settings, get_settings
from shared.crm import CrmContact, CrmUnavailableError
from shared.crm.in_memory_provider import InMemoryCrmProvider
from shared.database.connection import Database
from shared.events import DomainEvent
from shared.storage.local_provider import LocalStorageProvider

FINALIZED = "call.finalized"
ARTIFACTS = "post_call.artifacts_requested"
ANALYSIS = "post_call.analysis_requested"
CRM = "post_call.crm_update_requested"
TRANSFER = "call.transfer_requested"


class SavepointDatabase:
    """Production consumer transactions are savepoints; fixture rows never commit."""

    def __init__(self, connection):
        self.connection = connection

    @asynccontextmanager
    async def transaction(self):
        async with self.connection.transaction():
            yield self.connection

    async def fetch(self, *args):
        return await self.connection.fetch(*args)

    async def fetchrow(self, *args):
        return await self.connection.fetchrow(*args)

    async def fetchval(self, *args):
        return await self.connection.fetchval(*args)

    async def execute(self, *args):
        return await self.connection.execute(*args)


class CountingAnalyzer(KeywordCallAnalyzer):
    def __init__(self):
        self.count = 0

    async def analyze(self, facts):
        self.count += 1
        return await super().analyze(facts)


class CountingCrmProvider(InMemoryCrmProvider):
    def __init__(self):
        super().__init__()
        self.count = 0

    async def record_call_outcome(self, tenant_id, store_id, record):
        self.count += 1
        return await super().record_call_outcome(tenant_id, store_id, record)


class FakeRecordingDownloader:
    def __init__(self, error=None):
        self.error = error

    async def download(self, url):
        if self.error:
            raise self.error
        return DownloadedRecording(b"RIFF1234", "audio/wav")


class Scenario:
    """Own a tenant-isolated call and the real consumer, with injectable I/O fakes."""

    def __init__(self, connection, tmp_path, monkeypatch):
        self.connection = connection
        self.tmp_path = tmp_path
        self.monkeypatch = monkeypatch
        self.database = SavepointDatabase(connection)
        self.analyzer = CountingAnalyzer()
        self.crm = CountingCrmProvider()
        self.storage = LocalStorageProvider(str(tmp_path))
        self.downloader = FakeRecordingDownloader()

    async def setup(self):
        self.tenant, self.other, self.customer, self.call = [uuid4() for _ in range(4)]
        self.store = f"t11-store-{uuid4()}"
        self.phone = "+" + str(uuid4().int)[:14]
        for tenant in (self.tenant, self.other):
            await self.connection.execute(
                "INSERT INTO tenants(id,name,slug) VALUES($1,'T11',$2)", tenant, f"t11-{tenant}"
            )
        await self.connection.execute(
            "INSERT INTO customers(id,tenant_id,full_name,phone_number,email) VALUES($1,$2,'T11',$3,'t11@example.com')",
            self.customer,
            self.tenant,
            self.phone,
        )
        await self.connection.execute(
            "INSERT INTO calls(id,tenant_id,customer_id,provider_call_id,direction,status,transcript,recording_url) VALUES($1,$2,$3,$4,'inbound','finalized','User: Still not working, call me back','http://voice-simulator/x.wav')",
            self.call,
            self.tenant,
            self.customer,
            f"t11-{uuid4()}",
        )
        await self.connection.execute(
            "INSERT INTO tenant_integrations(tenant_id,provider,external_account_id) VALUES($1,'commerce',$2)",
            self.tenant,
            self.store,
        )
        self.crm.add_contact(self.store, self.phone, CrmContact("c", "T11", None, (), None))
        self.rebuild()

    def rebuild(self, **kwargs):
        self.consumer = PostCallProcessorConsumer(
            self.database,
            None,
            Settings(_env_file=None, service_name="post-call-processor", crm_provider="memory"),
            storage=self.storage,
            analyzer=self.analyzer,
            crm_provider=self.crm,
            recording_downloader=self.downloader,
            **kwargs,
        )

    def event(self, kind=FINALIZED, **updates):
        return DomainEvent(
            event_type=kind,
            source_service="test",
            tenant_id=str(self.tenant),
            call_id=str(self.call),
            payload={"outcome": "completed"},
            **updates,
        )

    async def events(self, kind=None):
        rows = await self.connection.fetch(
            "SELECT envelope FROM outbox_events WHERE tenant_id=$1 ORDER BY created_at,event_id",
            self.tenant,
        )
        return [r["envelope"] for r in rows if kind is None or r["envelope"]["event_type"] == kind]

    async def stored(self):
        return await self.connection.fetchrow(
            "SELECT * FROM calls WHERE tenant_id=$1 AND id=$2", self.tenant, self.call
        )

    async def artifacts(self):
        return await self.connection.fetch(
            "SELECT * FROM call_artifacts WHERE tenant_id=$1 AND call_id=$2 ORDER BY kind",
            self.tenant,
            self.call,
        )

    async def claimed(self, event):
        return await self.connection.fetchval(
            "SELECT EXISTS(SELECT 1 FROM processed_events WHERE consumer_name='post-call-processor' AND event_id=$1)",
            event.event_id,
        )

    async def finalized(self):
        event = self.event()
        assert await self.consumer._handle_once(event) == "success"
        return {e["event_type"]: DomainEvent.from_dict(e) for e in await self.events()}

    async def analyzed(self):
        chain = await self.finalized()
        assert await self.consumer._handle_once(chain[ANALYSIS]) == "success"
        chain.update({e["event_type"]: DomainEvent.from_dict(e) for e in await self.events()})
        return chain


def database_case(function):
    """Run each case in one event loop, with an outer transaction rolled back."""

    def run(tmp_path, monkeypatch):
        async def scenario():
            database = Database(get_settings().database_url, min_size=1, max_size=1)
            try:
                await asyncio.wait_for(database.connect(), 4)
            except (OSError, asyncpg.PostgresError, asyncio.TimeoutError):
                pytest.skip("Postgres unavailable; start the repository Compose stack")
            try:
                async with database.pool.acquire() as connection:
                    outer = connection.transaction()
                    await outer.start()
                    try:
                        case = Scenario(connection, tmp_path, monkeypatch)
                        await case.setup()
                        await function(case)
                    finally:
                        await outer.rollback()
            finally:
                await database.close()

        asyncio.run(scenario())

    run.__name__ = function.__name__
    return run


@database_case
async def test_tp16_finalized_only_emits_and_deduplicates(s):
    event = s.event()
    before = dict(await s.stored())
    assert await s.consumer._handle_once(event) == "success"
    events = await s.events()
    assert {e["event_type"] for e in events} == {ARTIFACTS, ANALYSIS}
    assert len(events) == 2
    for e in events:
        assert (e["tenant_id"], e["call_id"], e["causation_id"], e["correlation_id"]) == (
            str(s.tenant),
            str(s.call),
            event.event_id,
            event.correlation_id,
        )
    assert next(e for e in events if e["event_type"] == ARTIFACTS)["payload"] == {
        "recording_url": "http://voice-simulator/x.wav",
        "has_transcript": True,
    }
    assert next(e for e in events if e["event_type"] == ANALYSIS)["payload"] == {
        "outcome": "completed",
        "ended_reason": None,
        "provider_summary": None,
    }
    assert dict(await s.stored()) == before
    assert not list(s.tmp_path.rglob("*.json"))
    assert s.analyzer.count == s.crm.count == 0
    assert await s.consumer._handle_once(event) == "duplicate"
    assert len(await s.events()) == 2


@database_case
async def test_tp17_empty_call_only_requests_analysis(s):
    await s.connection.execute(
        "UPDATE calls SET transcript=NULL,recording_url=NULL WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
    )
    assert set(await s.finalized()) == {ANALYSIS}


@database_case
async def test_tp18_processed_call_does_not_request_follow_ups(s):
    await s.connection.execute(
        "UPDATE calls SET post_processed_at=now() WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
    )
    assert await s.finalized() == {}


async def wrong_tenant(s, kind):
    event = s.event(kind).model_copy(update={"tenant_id": str(s.other)})
    with pytest.raises(ValueError):
        await s.consumer._handle_once(event)
    assert not await s.claimed(event)
    assert await s.events() == []
    assert await s.artifacts() == []
    assert s.analyzer.count == s.crm.count == 0
    assert not list(s.tmp_path.rglob("*.json"))
    assert (await s.stored())["post_processed_at"] is None


@database_case
async def test_tp19_finalized_rejects_wrong_tenant(s):
    await wrong_tenant(s, FINALIZED)


@database_case
async def test_tp20_artifacts_replay_is_duplicate_without_io(s):
    event = (await s.finalized())[ARTIFACTS]
    assert await s.consumer._handle_once(event) == "success"
    rows = await s.artifacts()
    assert {r["kind"] for r in rows} == {"transcript", "recording"}
    files = {s.tmp_path / r["storage_key"] for r in rows}
    times = {p: p.stat().st_mtime_ns for p in files}
    metric = POST_CALL_RECORDING_DOWNLOADS.labels("downloaded")._value
    before = metric.get()
    assert await s.consumer._handle_once(event) == "duplicate"
    assert times == {p: p.stat().st_mtime_ns for p in files}
    assert metric.get() == before
    assert len(await s.events("artifact.stored")) == 2


@database_case
async def test_tp21_new_artifacts_event_skips_existing_objects(s):
    event = (await s.finalized())[ARTIFACTS]
    await s.consumer._handle_once(event)
    files = list(s.tmp_path.rglob("*.*"))
    times = {p: p.stat().st_mtime_ns for p in files}
    metric = POST_CALL_RECORDING_DOWNLOADS.labels("downloaded")._value
    before = metric.get()
    assert await s.consumer._handle_once(event.model_copy(update={"event_id": str(uuid4())})) == "success"
    assert times == {p: p.stat().st_mtime_ns for p in files}
    assert metric.get() == before
    assert len(await s.events("artifact.stored")) == 2


@database_case
async def test_tp22_recording_failure_keeps_transcript(s):
    s.downloader = FakeRecordingDownloader(RecordingDownloadError("url_not_allowed", "blocked"))
    s.rebuild()
    event = (await s.finalized())[ARTIFACTS]
    assert await s.consumer._handle_once(event) == "success"
    assert [r["kind"] for r in await s.artifacts()] == ["transcript"]
    assert len(await s.events("artifact.stored")) == 1


@database_case
async def test_tp23_artifacts_reject_wrong_tenant_before_upload(s):
    await wrong_tenant(s, ARTIFACTS)


@database_case
async def test_tp24_analysis_saves_conclusions_and_independent_crm_request(s):
    chain = await s.analyzed()
    row = await s.stored()
    assert row["intent"] and row["summary"] and row["post_processed_at"]
    assert row["resolution_status"] == "callback_scheduled"
    assert row["crm_synced_at"] is None
    assert s.crm.count == 0
    assert len(await s.events("call_job.scheduled")) == 1
    assert len(await s.events("notification.requested")) >= 1
    assert len(await s.events(CRM)) == len(await s.events("call.post_processed")) == 1
    assert chain["call.post_processed"].payload["crm_update_requested"] is True
    count = len(await s.events())
    assert await s.consumer._handle_once(chain[ANALYSIS]) == "duplicate"
    assert s.analyzer.count == 1
    assert len(await s.events()) == count


@database_case
async def test_tp25_two_prepared_analysis_deliveries_only_commit_once(s):
    event = (await s.finalized())[ANALYSIS]
    second = event.model_copy(update={"event_id": str(uuid4())})
    prepared = await s.consumer.prepare(second)
    await s.consumer._handle_once(event)
    async with s.database.transaction() as connection:
        await s.consumer.handle_prepared(second, connection, prepared)
    for kind in ("call.post_processed", "call_job.scheduled", CRM):
        assert len(await s.events(kind)) == 1


@database_case
async def test_tp26_analysis_rejects_wrong_tenant_before_analyzing(s):
    await wrong_tenant(s, ANALYSIS)


@database_case
async def test_tp27_crm_updates_once_and_marks_synced(s):
    event = (await s.analyzed())[CRM]
    assert await s.consumer._handle_once(event) == "success"
    assert (await s.stored())["crm_synced_at"] is not None
    record = s.crm.records_by_store[s.store][str(s.call)]
    assert (record.intent, record.resolution_status, record.summary) == tuple(
        event.payload[k] for k in ("intent", "resolution_status", "summary")
    )
    assert await s.consumer._handle_once(event) == "duplicate"
    assert s.crm.count == 1


@database_case
async def test_tp28_crm_outage_preserves_analysis_and_can_retry(s):
    event = (await s.analyzed())[CRM]
    s.crm.unavailable = True
    with pytest.raises(CrmUnavailableError):
        await s.consumer._handle_once(event)
    assert not await s.claimed(event)
    row = await s.stored()
    assert row["crm_synced_at"] is None and row["post_processed_at"] is not None
    assert len(await s.events("call.post_processed")) == 1
    s.crm.unavailable = False
    assert await s.consumer._handle_once(event) == "success"
    assert len(s.crm.records_by_store[s.store]) == 1
    assert (await s.stored())["crm_synced_at"] is not None


@database_case
async def test_tp29_unknown_crm_contact_completes_without_sync_marker(s):
    event = (await s.analyzed())[CRM]
    s.crm.contacts_by_store.clear()
    metric = POST_CALL_CRM_UPDATES.labels("not_updated")._value
    before = metric.get()
    assert await s.consumer._handle_once(event) == "success"
    assert (await s.stored())["crm_synced_at"] is None
    assert metric.get() == before + 1


@database_case
async def test_tp30_crm_skips_removed_store_and_existing_sync_marker(s):
    event = (await s.analyzed())[CRM]
    await s.connection.execute("DELETE FROM tenant_integrations WHERE tenant_id=$1", s.tenant)
    metric = POST_CALL_CRM_UPDATES.labels("skipped_no_store")._value
    before = metric.get()
    assert await s.consumer._handle_once(event) == "success"
    assert s.crm.count == 0 and metric.get() == before + 1
    await s.connection.execute(
        "UPDATE calls SET crm_synced_at=now() WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
    )
    timestamp = (await s.stored())["crm_synced_at"]
    metric = POST_CALL_CRM_UPDATES.labels("already_synced")._value
    before = metric.get()
    assert await s.consumer._handle_once(event.model_copy(update={"event_id": str(uuid4())})) == "success"
    assert s.crm.count == 0 and metric.get() == before + 1
    assert (await s.stored())["crm_synced_at"] == timestamp


@database_case
async def test_tp31_crm_rejects_wrong_tenant_before_provider_write(s):
    await wrong_tenant(s, CRM)


@database_case
async def test_tp32_transfer_remains_live_heads_up_and_deduplicates(s):
    assert s.consumer.interested_event_types == {
        FINALIZED,
        ARTIFACTS,
        ANALYSIS,
        CRM,
        TRANSFER,
        "call.report.enriched",
    }
    event = s.event(TRANSFER)
    assert await s.consumer.prepare(event) is None
    assert await s.consumer._handle_once(event) == "success"
    events = await s.events("notification.requested")
    assert len(events) == 1 and events[0]["payload"]["template"] == "human_handoff"
    assert await s.consumer._handle_once(event) == "duplicate"
    assert len(await s.events("notification.requested")) == 1


@database_case
async def test_tp33_missing_identifiers_are_acknowledged_without_work(s):
    for kind in (FINALIZED, ARTIFACTS, ANALYSIS, CRM):
        for missing in ("tenant_id", "call_id"):
            event = s.event(kind).model_copy(update={missing: None})
            assert await s.consumer.prepare(event) is None
            async with s.database.transaction() as connection:
                await s.consumer.handle_prepared(event, connection, None)
    assert await s.events() == []
    assert s.analyzer.count == s.crm.count == 0


@database_case
async def test_tp34_factory_uses_shared_crm_and_old_package_removed(s):
    consumer = PostCallProcessorConsumer(
        s.database,
        None,
        Settings(_env_file=None, crm_provider="memory"),
        storage=s.storage,
        analyzer=s.analyzer,
        recording_downloader=s.downloader,
    )
    assert isinstance(consumer.crm_step.crm_provider, InMemoryCrmProvider)
    consumer.crm_step.crm_provider.add_contact(s.store, s.phone, CrmContact("c", None, None, (), None))
    s.consumer = consumer
    event = (await s.analyzed())[CRM]
    await consumer._handle_once(event)
    assert str(s.call) in consumer.crm_step.crm_provider.records_by_store[s.store]
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("services.post_call_processor.crm.base")
    assert not Path("services/post_call_processor/crm/__init__.py").exists()


@database_case
async def test_tp35_analyzer_error_retries_without_conclusions(s):
    class BrokenAnalyzer:
        async def analyze(self, facts):
            raise RuntimeError("boom")

    s.analyzer = BrokenAnalyzer()
    s.rebuild()
    event = (await s.finalized())[ANALYSIS]
    with pytest.raises(RuntimeError, match="boom"):
        await s.consumer._handle_once(event)
    assert not await s.claimed(event)
    assert (await s.stored())["post_processed_at"] is None
    assert len(await s.events()) == 2


@database_case
async def test_tp36_crm_success_db_failure_retries_idempotently(s):
    event = (await s.analyzed())[CRM]
    original = repository.mark_crm_synced
    state = SimpleNamespace(first=True)

    async def fail_once(*args):
        if state.first:
            state.first = False
            raise OSError("db unavailable")
        return await original(*args)

    s.monkeypatch.setattr(repository, "mark_crm_synced", fail_once)
    with pytest.raises(OSError):
        await s.consumer._handle_once(event)
    assert not await s.claimed(event)
    assert (await s.stored())["crm_synced_at"] is None
    assert await s.consumer._handle_once(event) == "success"
    assert len(s.crm.records_by_store[s.store]) == 1
    assert (await s.stored())["crm_synced_at"] is not None


@database_case
async def test_tp37_analysis_before_artifacts_completes_independently(s):
    chain = await s.analyzed()
    assert await s.consumer._handle_once(chain[ARTIFACTS]) == "success"
    assert len(await s.artifacts()) == 2
    assert len(await s.events("call.post_processed")) == 1


@database_case
async def test_tp39_transcript_storage_failure_still_stores_recording(s):
    class PartialStorage(LocalStorageProvider):
        async def put_object(self, key, data, content_type):
            if key.endswith("transcript.json"):
                raise OSError("transcript failed")
            return await super().put_object(key, data, content_type)

    s.storage = PartialStorage(str(s.tmp_path))
    s.rebuild()
    event = (await s.finalized())[ARTIFACTS]
    assert await s.consumer._handle_once(event) == "success"
    rows = await s.artifacts()
    assert [r["kind"] for r in rows] == ["recording"]
    assert (s.tmp_path / rows[0]["storage_key"]).is_file()
    assert len(await s.events("artifact.stored")) == 1


@database_case
async def test_tp40_removed_customer_or_phones_skip_crm(s):
    event = (await s.analyzed())[CRM]
    for change in ("customer", "phones"):
        async with s.connection.transaction():
            if change == "customer":
                await s.connection.execute(
                    "UPDATE calls SET customer_id=NULL WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
                )
            else:
                await s.connection.execute(
                    "UPDATE calls SET customer_id=$3,customer_phone=NULL WHERE tenant_id=$1 AND id=$2",
                    s.tenant,
                    s.call,
                    s.customer,
                )
                await s.connection.execute(
                    "UPDATE customers SET phone_number='' WHERE tenant_id=$1 AND id=$2", s.tenant, s.customer
                )
            metric = POST_CALL_CRM_UPDATES.labels("skipped_no_customer")._value
            before = metric.get()
            assert (
                await s.consumer._handle_once(event.model_copy(update={"event_id": str(uuid4())}))
                == "success"
            )
            assert s.crm.count == 0 and metric.get() == before + 1
            assert (await s.stored())["crm_synced_at"] is None


@database_case
async def test_tp41_messages_only_call_archives_conversation(s):
    await s.connection.execute(
        "UPDATE calls SET transcript=NULL,recording_url=NULL WHERE tenant_id=$1 AND id=$2", s.tenant, s.call
    )
    await s.connection.execute(
        "INSERT INTO call_messages(tenant_id,call_id,position,role,content) VALUES($1,$2,0,'user','Message only')",
        s.tenant,
        s.call,
    )
    event = (await s.finalized())[ARTIFACTS]
    assert event.payload["has_transcript"] is True
    await s.consumer._handle_once(event)
    rows = await s.artifacts()
    document = json.loads((s.tmp_path / rows[0]["storage_key"]).read_text())
    assert document["messages"][0]["content"] == "Message only"


@database_case
async def test_tp42_artifacts_read_current_database_not_stale_payload(s):
    event = s.event(ARTIFACTS).model_copy(
        update={"payload": {"has_transcript": False, "recording_url": None}}
    )
    assert await s.consumer._handle_once(event) == "success"
    assert {r["kind"] for r in await s.artifacts()} == {"transcript", "recording"}


async def saved_memories(s, tenant_id=None):
    return await s.connection.fetch(
        "SELECT * FROM customer_memories WHERE tenant_id=$1", tenant_id or s.tenant
    )


@database_case
async def test_conversation_is_remembered_once_masked_and_with_a_vector(s):
    await s.connection.execute(
        """UPDATE calls SET transcript='User: Call me on +15551234567 or bob@example.com',
                  ended_at='2026-11-01T10:00:00Z' WHERE tenant_id=$1 AND id=$2""",
        s.tenant,
        s.call,
    )
    event = (await s.finalized())[ANALYSIS]
    late_twin = event.model_copy(update={"event_id": str(uuid4())})
    prepared_twin = await s.consumer.prepare(late_twin)  # prepared before the first one commits

    assert await s.consumer._handle_once(event) == "success"
    assert await s.consumer._handle_once(event) == "duplicate"
    async with s.database.transaction() as connection:
        await s.consumer.handle_prepared(late_twin, connection, prepared_twin)

    rows = await saved_memories(s)
    assert len(rows) == 1
    memory = rows[0]
    assert (memory["customer_id"], memory["kind"]) == (s.customer, "call_summary")
    assert memory["source_key"] == f"call:{s.call}"
    assert "+1555***4567" in memory["content"] and "b***@example.com" in memory["content"]
    assert "+15551234567" not in memory["content"] and "bob@" not in memory["content"]
    assert memory["embedding"] is not None and memory["embedding_model"] == "hashing-384"
    assert memory["occurred_at"].isoformat() == "2026-11-01T10:00:00+00:00"


@database_case
async def test_memory_is_saved_without_vector_when_the_embedding_service_is_down(s):
    # A provider without an API key fails at once, like an outage does.
    s.consumer.analysis_step.settings = Settings(
        _env_file=None, embedding_provider="openai", openai_api_key=""
    )
    await s.analyzed()
    rows = await saved_memories(s)
    assert len(rows) == 1 and rows[0]["content"]
    assert rows[0]["embedding"] is None and rows[0]["embedding_model"] is None
    assert (await s.stored())["post_processed_at"] is not None


@database_case
async def test_failed_commit_leaves_no_memory_behind(s):
    event = (await s.finalized())[ANALYSIS]

    async def unavailable(*args):
        raise RuntimeError("database write unavailable")

    with s.monkeypatch.context() as patch:
        patch.setattr(repository, "get_tenant_alert_email", unavailable)  # runs after the memory is written
        with pytest.raises(RuntimeError):
            await s.consumer._handle_once(event)
    assert await saved_memories(s) == []
    assert await s.consumer._handle_once(event) == "success"
    assert len(await saved_memories(s)) == 1


@database_case
async def test_wrong_tenant_event_never_writes_a_memory(s):
    await wrong_tenant(s, ANALYSIS)
    assert await saved_memories(s) == [] and await saved_memories(s, s.other) == []
