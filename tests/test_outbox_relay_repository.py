"""Prove relay quarantine stores masked data while preserving lookup columns; no Docker needed."""

import asyncio
import json
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.outbox_relay.repository import insert_dead_letter
from shared.events import base_consumer

TENANT = "00000000-0000-0000-0000-000000000001"


class FakeConnection:
    """Capture persisted dead letters at the database boundary."""

    def __init__(self):
        self.rows = []

    async def execute(self, query, *arguments):
        assert "INSERT INTO dead_letter_events" in query
        self.rows.append(arguments)


def test_tp19_relay_masks_envelope_and_unknown_keys_preserving_columns():
    envelope = {
        "event_id": TENANT,
        "tenant_id": TENANT,
        "call_id": TENANT,
        "customer_name": "Bob Smith",
        "payload": {"phone": "+15551234567"},
    }
    connection = FakeConnection()
    asyncio.run(insert_dead_letter(connection, "outbox-relay", TENANT, "call.ended", envelope, "bad", TENANT))
    row = connection.rows[0]
    assert "+15551234567" not in json.dumps(row[3]) and row[3]["customer_name"] == "B***"
    assert row[3] == base_consumer.mask_dead_letter_envelope(envelope)
    assert row[:3] == ("outbox-relay", TENANT, "call.ended") and row[5] == TENANT
    assert all(row[3][key] == TENANT for key in ("event_id", "tenant_id", "call_id"))


def test_tp20_relay_masks_non_dict_poison_envelopes():
    connection = FakeConnection()
    for envelope in ("call +15551234567", ["+15551234567"]):
        asyncio.run(insert_dead_letter(connection, "outbox-relay", TENANT, "bad", envelope, "bad", TENANT))
        stored = connection.rows[-1][3]
        assert "+15551234567" not in json.dumps(stored)
        assert stored == base_consumer.mask_dead_letter_value(envelope)
