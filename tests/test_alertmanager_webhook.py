"""Unit tests for the Alertmanager webhook handler (fake database, no Docker)."""

import asyncio
from contextlib import asynccontextmanager
from uuid import UUID

from services.api_service.alerts.schemas import AlertmanagerAlert, AlertmanagerWebhookPayload
from services.api_service.alerts.service import (
    AlertmanagerWebhookHandler,
    build_alert_event,
    build_dedupe_key,
    choose_severity,
    parse_tenant_label,
)
from shared.events import EventType
from shared.tenancy import DEFAULT_TENANT_ID, SECOND_TENANT_ID


class FakeConnection:
    """Answers the three queries the handler runs: tenant lookup, inbox insert, outbox insert."""

    def __init__(self, known_tenants: set[str]):
        self.known_tenants = known_tenants
        self.inbox_keys: set[str] = set()
        self.outbox_envelopes: list[dict] = []
        self.inbox_tenants: list = []

    async def fetchval(self, query: str, *args):
        if "FROM tenants" in query:
            return 1 if str(args[0]) in self.known_tenants else None
        if "INSERT INTO inbox_events" in query:
            provider, key, _message_type, _payload, tenant_id = args
            if (provider, key) in self.inbox_keys:
                return None
            self.inbox_keys.add((provider, key))
            self.inbox_tenants.append(tenant_id)
            return 1
        raise AssertionError(f"unexpected query {query}")

    async def execute(self, query: str, *args):
        assert "INSERT INTO outbox_events" in query
        self.outbox_envelopes.append(args[3])
        return "INSERT 0 1"


class FakeDatabase:
    def __init__(self, connection: FakeConnection):
        self.connection = connection

    @asynccontextmanager
    async def transaction(self):
        yield self.connection


def firing_alert(**overrides) -> AlertmanagerAlert:
    values = {
        "status": "firing",
        "labels": {"alertname": "ServiceDown", "severity": "critical", "instance": "api:8010"},
        "annotations": {"summary": "api is down"},
        "startsAt": "2026-11-26T10:00:00Z",
        "fingerprint": "abc123",
    }
    values.update(overrides)
    return AlertmanagerAlert(**values)


def test_dedupe_key_is_fingerprint_plus_start_time():
    assert build_dedupe_key(firing_alert()) == "alertmanager:abc123:2026-11-26T10:00:00Z"


def test_unknown_severity_becomes_warning():
    alert = firing_alert(labels={"alertname": "X", "severity": "page-everyone"})
    assert choose_severity(alert) == "warning"


def test_tenant_label_must_be_a_uuid():
    assert parse_tenant_label(firing_alert(labels={"tenant_id": "acme"})) is None
    assert parse_tenant_label(firing_alert(labels={"tenant_id": SECOND_TENANT_ID})) == UUID(SECOND_TENANT_ID)


def test_alert_event_matches_contract():
    event = build_alert_event(firing_alert(), UUID(DEFAULT_TENANT_ID))
    assert event.event_type == EventType.ALERT_RAISED
    assert event.tenant_id == DEFAULT_TENANT_ID
    assert set(event.payload) == {"alert_name", "severity", "message", "details"}
    assert event.payload["message"] == "api is down"


def test_handler_raises_one_event_per_firing_and_dedupes_resends():
    connection = FakeConnection(known_tenants={DEFAULT_TENANT_ID, SECOND_TENANT_ID})
    handler = AlertmanagerWebhookHandler(FakeDatabase(connection))
    payload = AlertmanagerWebhookPayload(
        alerts=[
            firing_alert(),
            firing_alert(status="resolved", fingerprint="old"),
            firing_alert(fingerprint="tenant-alert", labels={"alertname": "PaymentFailures",
                                                             "severity": "warning", "tenant_id": SECOND_TENANT_ID}),
        ]
    )

    first = asyncio.run(handler.handle(payload))
    second = asyncio.run(handler.handle(payload))   # Alertmanager repeat_interval re-send

    assert first["raised"] == 2
    assert second["raised"] == 0 and second["duplicates"] == 2
    assert len(connection.outbox_envelopes) == 2
    tenants = sorted(envelope["tenant_id"] for envelope in connection.outbox_envelopes)
    assert tenants == sorted([DEFAULT_TENANT_ID, SECOND_TENANT_ID])


def test_unknown_tenant_label_falls_back_to_platform_tenant():
    connection = FakeConnection(known_tenants={DEFAULT_TENANT_ID})
    handler = AlertmanagerWebhookHandler(FakeDatabase(connection))
    unknown_tenant = "11111111-1111-1111-1111-111111111111"
    payload = AlertmanagerWebhookPayload(
        alerts=[firing_alert(labels={"alertname": "X", "severity": "warning", "tenant_id": unknown_tenant})]
    )
    asyncio.run(handler.handle(payload))
    assert connection.outbox_envelopes[0]["tenant_id"] == DEFAULT_TENANT_ID
