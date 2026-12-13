"""Prove consumer preparation, rollback and masked dead letters with fakes; no Docker needed."""

import asyncio
import copy
import json
import os
from contextlib import asynccontextmanager
from uuid import UUID

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from prometheus_client import REGISTRY

from services.audit_writer.consumer import AuditWriterConsumer
from shared.config import Settings
from shared.events import base_consumer
from shared.events.base_consumer import BaseEventConsumer
from shared.events.domain_event import DomainEvent
from shared.events.event_bus import ReceivedMessage
from shared.events.retry_policy import PendingMessage
from shared.security.redaction import mask_pii

TENANT = "00000000-0000-0000-0000-000000000001"
CALL_ID = "00000000-0000-0000-0000-000000000012"
PHONE = "+15551234567"
EMAIL = "bob@example.com"


def make_event(**overrides):
    fields = dict(
        event_type="notification.requested",
        tenant_id=TENANT,
        call_id=CALL_ID,
        payload={
            "customer_phone": PHONE,
            "customer_name": "Bob Smith",
            "recipient": EMAIL,
            "call_job_id": CALL_ID,
            "messages": [{"content": "call me on +15557654321"}],
        },
    )
    fields.update(overrides)
    return DomainEvent(**fields)


def message_for(event):
    return ReceivedMessage("1-0", event, event.to_json())


class FakeConnection:
    """Buffer claims and business rows until the surrounding transaction commits."""

    def __init__(self, database):
        self.database = database
        self.processed = set(database.processed)
        self.rows = list(database.rows)

    async def fetchval(self, query, *arguments):
        if "INSERT INTO processed_events" in query:
            key = arguments[:2]
            if self.database.lose_claim or key in self.processed:
                return None
            self.processed.add(key)
            return arguments[1]
        if "INSERT INTO audit_log" in query:
            self.rows.append({"event_id": arguments[0], "payload": arguments[6]})
            return len(self.rows)
        raise AssertionError(query)

    async def execute(self, query, value):
        assert query == "business row"
        self.rows.append(value)


class FakeDatabase:
    """Model committed state and rollback without exposing a pool pre-check."""

    def __init__(self):
        self.processed = set()
        self.rows = []
        self.dead_letters = []
        self.transactions = 0
        self.open_transactions = 0
        self.lose_claim = False
        self.fail_dead_letter = False

    @asynccontextmanager
    async def transaction(self):
        self.transactions += 1
        self.open_transactions += 1
        connection = FakeConnection(self)
        try:
            yield connection
        except BaseException:
            raise
        else:
            self.processed = connection.processed
            self.rows = connection.rows
        finally:
            self.open_transactions -= 1

    async def execute(self, query, *arguments):
        assert "INSERT INTO dead_letter_events" in query
        if self.fail_dead_letter:
            raise OSError("db down")
        self.dead_letters.append(arguments)


class PreparingDatabase(FakeDatabase):
    """Provide the committed-key read used only by preparing consumers."""

    read_error = None

    async def fetchval(self, query, *arguments):
        assert "SELECT 1 FROM processed_events" in query
        assert "consumer_name = $1 AND event_id = $2" in query
        assert self.open_transactions == 0
        if self.read_error:
            raise self.read_error
        return 1 if arguments in self.processed else None


class FakeEventBus:
    """Retain acknowledgements, diagnostics and due deliveries for observable assertions."""

    def __init__(self):
        self.acknowledged = []
        self.dead_letters = []
        self.message = None
        self.pending = []

    async def acknowledge(self, group_name, message_id):
        self.acknowledged.append(message_id)

    async def publish_dead_letter(self, consumer_name, raw_data, error_message):
        self.dead_letters.append((raw_data, error_message))

    async def claim_messages(self, *arguments):
        return [self.message] if self.message else []

    async def list_pending(self, *arguments):
        return self.pending


class LegacyConsumer(BaseEventConsumer):
    """Exercise the unchanged single-hook API."""

    consumer_name = "spec04-legacy"

    async def handle_event(self, event, connection):
        await connection.execute("business row", event.payload)


class PreparingConsumer(LegacyConsumer):
    """Observe provider execution outside the transaction and use its result inside."""

    consumer_name = "spec04-preparing"

    def __init__(self, *arguments):
        super().__init__(*arguments)
        self.prepare_count = 0
        self.open_counts = []
        self.result = {"provider_id": "p-1"}
        self.prepare_error = None
        self.handler_failures = 0
        self.check_identity = False

    async def prepare(self, event):
        self.prepare_count += 1
        self.open_counts.append(self.database.open_transactions)
        if self.prepare_error:
            raise self.prepare_error
        return self.result

    async def handle_prepared(self, event, connection, prepared):
        await connection.execute("business row", prepared is self.result if self.check_identity else prepared)
        if self.handler_failures:
            self.handler_failures -= 1
            raise RuntimeError("write failed")


def consumer_setup(kind=PreparingConsumer, database=None):
    database = database if database is not None else PreparingDatabase()
    bus = FakeEventBus()
    consumer = kind(database, bus, Settings(consumer_max_retries=3))
    event = make_event()
    bus.message = message_for(event)
    return consumer, database, bus, event


def metric(consumer, event, outcome):
    return (
        REGISTRY.get_sample_value(
            "events_consumed_total",
            {"consumer": consumer.consumer_name, "event_type": event.event_type, "outcome": outcome},
        )
        or 0
    )


def dead_letter_pending(consumer, bus, deliveries=4):
    return PendingMessage(bus.message.message_id, 100_000, deliveries, consumer.worker_name)


def test_tp01_envelope_masks_nested_pii_keeps_headers_and_does_not_mutate():
    envelope = make_event().model_dump(mode="json")
    original = copy.deepcopy(envelope)
    masked = base_consumer.mask_dead_letter_envelope(envelope)
    assert all(masked[key] == envelope[key] for key in envelope if key != "payload")
    assert masked["payload"] == {
        "customer_phone": "+1555***4567",
        "customer_name": "B***",
        "recipient": "b***@example.com",
        "call_job_id": CALL_ID,
        "messages": [{"content": "call me on +1555***4321"}],
    }
    assert envelope == original


def test_tp02_secret_keys_win_and_only_hyphenated_uuids_survive():
    mask = base_consumer.mask_dead_letter_value
    assert mask({"api_key": CALL_ID, "token": "abc"}) == {"api_key": "***", "token": "***"}
    ordinary = {"nested": [None, True, 42, {"customer_name": "Bob", "phone": PHONE}]}
    assert mask(ordinary) == mask_pii(ordinary)
    digits = "ref 12345678901234567890123456789012"
    assert mask(digits) != digits
    assert mask(f"call {CALL_ID} at {PHONE}") == f"call {CALL_ID} at +1555***4567"


def test_tp03_unknown_top_level_secret_and_name_are_masked():
    masked = base_consumer.mask_dead_letter_envelope(
        {"event_id": CALL_ID, "api_token": "abc", "customer_name": "Bob Smith", "payload": {}}
    )
    assert masked == {"event_id": CALL_ID, "api_token": "***", "customer_name": "B***", "payload": {}}


def test_tp04_masked_envelope_parses_with_original_identity():
    event = make_event()
    replay = DomainEvent.from_dict(base_consumer.mask_dead_letter_envelope(event.model_dump(mode="json")))
    assert (replay.event_id, replay.event_type, replay.tenant_id, replay.call_id) == (
        event.event_id,
        event.event_type,
        event.tenant_id,
        event.call_id,
    )


def test_tp05_audit_writer_commits_once_and_duplicate_preserves_metrics():
    consumer, database, bus, event = consumer_setup(AuditWriterConsumer, FakeDatabase())
    before = metric(consumer, event, "success")
    asyncio.run(consumer._process_message(bus.message))
    assert len(database.rows) == 1 and database.transactions == 1
    assert bus.acknowledged == ["1-0"]
    assert metric(consumer, event, "success") == before + 1
    before = metric(consumer, event, "duplicate")
    asyncio.run(consumer._process_message(bus.message))
    assert len(database.rows) == 1 and database.transactions == 2
    assert bus.acknowledged == ["1-0", "1-0"]
    assert metric(consumer, event, "duplicate") == before + 1


def test_tp06_audit_writer_missing_tenant_retries_then_dead_letters():
    consumer, database, bus, _ = consumer_setup(AuditWriterConsumer, FakeDatabase())
    event = make_event(tenant_id=None)
    bus.message = message_for(event)
    before = metric(consumer, event, "retry")
    asyncio.run(consumer._process_message(bus.message))
    assert database.rows == [] and database.processed == set() and bus.acknowledged == []
    assert metric(consumer, event, "retry") == before + 1
    before = metric(consumer, event, "dead_letter")
    asyncio.run(consumer._dead_letter_pending_message(dead_letter_pending(consumer, bus)))
    assert len(database.dead_letters) == 1
    assert "MissingEventTenantError" in database.dead_letters[0][4]
    assert bus.acknowledged == ["1-0"]
    assert metric(consumer, event, "dead_letter") == before + 1


def test_tp07_default_hooks_delegate_to_the_existing_handler():
    consumer, database, _, event = consumer_setup(LegacyConsumer, FakeDatabase())

    async def run():
        assert await consumer.prepare(event) is None
        async with database.transaction() as connection:
            await consumer.handle_prepared(event, connection, None)

    asyncio.run(run())
    assert database.rows == [event.payload]


def test_tp08_preparation_runs_outside_transaction_and_result_commits():
    consumer, database, bus, event = consumer_setup()
    before = metric(consumer, event, "success")
    asyncio.run(consumer._process_message(bus.message))
    assert database.rows == [{"provider_id": "p-1"}]
    assert consumer.open_counts == [0] and database.transactions == 1
    assert database.processed == {(consumer.consumer_name, event.event_id)}
    assert bus.acknowledged == ["1-0"]
    assert metric(consumer, event, "success") == before + 1


def test_tp09_committed_duplicate_skips_preparation_and_transaction():
    consumer, database, bus, event = consumer_setup()
    database.processed.add((consumer.consumer_name, event.event_id))
    before = metric(consumer, event, "duplicate")
    asyncio.run(consumer._process_message(bus.message))
    assert consumer.prepare_count == 0 and database.transactions == 0 and database.rows == []
    assert bus.acknowledged == ["1-0"]
    assert metric(consumer, event, "duplicate") == before + 1


def test_tp10_losing_claim_discards_preparation_without_business_write():
    consumer, database, bus, event = consumer_setup()
    database.lose_claim = True
    before = metric(consumer, event, "duplicate")
    asyncio.run(consumer._process_message(bus.message))
    assert consumer.prepare_count == 1 and database.rows == []
    assert bus.acknowledged == ["1-0"]
    assert metric(consumer, event, "duplicate") == before + 1


def test_tp11_provider_error_retries_then_preserves_error_in_dead_letter():
    consumer, database, bus, event = consumer_setup()
    consumer.prepare_error = RuntimeError("provider down")
    before = metric(consumer, event, "retry")
    asyncio.run(consumer._process_message(bus.message))
    assert database.transactions == 0 and database.processed == set() and bus.acknowledged == []
    assert metric(consumer, event, "retry") == before + 1
    asyncio.run(consumer._dead_letter_pending_message(dead_letter_pending(consumer, bus)))
    assert len(database.dead_letters) == 1 and "provider down" in database.dead_letters[0][4]
    assert bus.acknowledged == ["1-0"]


def test_tp12_handler_rollback_allows_preparation_again_on_redelivery():
    consumer, database, bus, _ = consumer_setup()
    consumer.handler_failures = 1
    asyncio.run(consumer._process_message(bus.message))
    assert database.rows == [] and database.processed == set() and bus.acknowledged == []
    asyncio.run(consumer._process_message(bus.message))
    assert consumer.prepare_count == 2
    assert database.rows == [{"provider_id": "p-1"}] and bus.acknowledged == ["1-0"]


def test_tp13_precheck_database_error_does_not_start_preparation():
    consumer, database, bus, event = consumer_setup()
    database.read_error = OSError("db down")
    before = metric(consumer, event, "retry")
    asyncio.run(consumer._process_message(bus.message))
    assert consumer.prepare_count == 0 and database.transactions == 0 and bus.acknowledged == []
    assert metric(consumer, event, "retry") == before + 1


def test_tp14_parsed_dead_letter_masks_table_and_stream_with_raw_identity_columns():
    consumer, database, bus, event = consumer_setup()
    asyncio.run(consumer._dead_letter(event, event.to_json(), "failed"))
    row = database.dead_letters[0]
    assert PHONE not in json.dumps(row[3]) and EMAIL not in json.dumps(row[3])
    assert row[3] == base_consumer.mask_dead_letter_envelope(event.model_dump(mode="json"))
    assert row[:3] == (consumer.consumer_name, event.event_id, event.event_type)
    assert row[5] == UUID(TENANT)
    assert json.loads(bus.dead_letters[0][0]) == row[3]


def test_tp15_dead_letter_without_tenant_keeps_null_column_and_masks_payload():
    consumer, database, _, _ = consumer_setup()
    event = make_event(tenant_id=None)
    asyncio.run(consumer._dead_letter(event, event.to_json(), "failed"))
    assert database.dead_letters[0][5] is None
    assert PHONE not in json.dumps(database.dead_letters[0][3])


def test_tp16_unparseable_delivery_masks_raw_text_but_preserves_uuid():
    consumer, database, bus, _ = consumer_setup()
    raw = f'{{"event_id": "{CALL_ID}", "customer_phone": "{PHONE}"'
    message = ReceivedMessage("broken-0", None, raw)
    asyncio.run(consumer._process_message(message))
    stored = database.dead_letters[0][3]["raw"]
    assert PHONE not in stored and CALL_ID in stored
    assert bus.dead_letters[0][0] == stored and bus.acknowledged == ["broken-0"]


def test_tp17_failed_dead_letter_insert_still_masks_stream_and_leaves_pending():
    consumer, database, bus, event = consumer_setup()
    database.fail_dead_letter = True
    before = metric(consumer, event, "left_pending")
    asyncio.run(consumer._dead_letter_pending_message(dead_letter_pending(consumer, bus)))
    assert len(bus.dead_letters) == 1 and PHONE not in bus.dead_letters[0][0]
    assert bus.acknowledged == []
    assert metric(consumer, event, "left_pending") == before + 1


def test_tp18_legacy_consumer_requires_no_pool_fetchval():
    consumer, database, bus, event = consumer_setup(LegacyConsumer, FakeDatabase())
    asyncio.run(consumer._process_message(bus.message))
    assert database.rows == [event.payload] and database.transactions == 1
    assert bus.acknowledged == ["1-0"]


def test_tp23_prepared_object_reaches_handler_with_exact_identity():
    consumer, database, bus, _ = consumer_setup()
    consumer.result = object()
    consumer.check_identity = True
    asyncio.run(consumer._process_message(bus.message))
    assert database.rows == [True]


def test_tp24_json_scalars_and_uuid_names_follow_existing_key_rules():
    value = {"items": [None, True, False, 0, 1.25, "", [PHONE]], "customer_name": CALL_ID}
    original = copy.deepcopy(value)
    masked = base_consumer.mask_dead_letter_value(value)
    assert masked == {"items": [None, True, False, 0, 1.25, "", ["+1555***4567"]], "customer_name": "0***"}
    assert value == original


def test_tp25_reclaim_exhausts_preparation_retries_before_dead_lettering():
    consumer, database, bus, _ = consumer_setup()
    consumer.prepare_error = RuntimeError("provider down")
    asyncio.run(consumer._process_message(bus.message))
    for delivery_count in range(1, 4):
        bus.pending = [dead_letter_pending(consumer, bus, delivery_count)]
        asyncio.run(consumer.reclaim_pending_messages())
        assert bus.acknowledged == [] and database.dead_letters == []
    assert consumer.prepare_count == 4 and database.transactions == 0
    bus.pending = [dead_letter_pending(consumer, bus)]
    asyncio.run(consumer.reclaim_pending_messages())
    assert len(database.dead_letters) == 1 and "provider down" in database.dead_letters[0][4]
    assert bus.acknowledged == ["1-0"]
