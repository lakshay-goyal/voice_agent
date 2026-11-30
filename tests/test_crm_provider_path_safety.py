"""Prove standalone dot identifiers stay inside CRM URL segments; no Docker or network."""

import asyncio
import os
from uuid import UUID

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest

from shared.crm import CallOutcomeRecord
from shared.crm.mock_http_provider import MockHttpCrmProvider

TENANT = UUID("00000000-0000-0000-0000-000000000001")
PHONE = "+15550000001"


class FakeCrmServer:
    """Capture the paths received by the CRM and return small valid responses."""

    def __init__(self):
        self.paths = []

    def handle(self, request):
        self.paths.append(request.url.raw_path.split(b"?", 1)[0])
        if request.method == "PUT":
            return httpx.Response(200)
        if request.url.path.endswith("/customers"):
            return httpx.Response(200, json={"customer_id": "CUST-1"})
        return httpx.Response(200, json={"call_outcomes": []})

    def provider(self):
        return MockHttpCrmProvider("http://crm", transport=httpx.MockTransport(self.handle))


@pytest.mark.parametrize("store_id,encoded", [(".", b"%2E"), ("..", b"%2E%2E")])
def test_read_dot_store_id_keeps_both_crm_endpoints(store_id, encoded):
    server = FakeCrmServer()
    contact = asyncio.run(server.provider().find_contact(TENANT, store_id, PHONE))
    assert contact.external_id == "CUST-1"
    assert server.paths == [
        b"/stores/" + encoded + b"/customers",
        b"/stores/" + encoded + b"/call-outcomes",
    ]


@pytest.mark.parametrize("store_id,encoded", [(".", b"%2E"), ("..", b"%2E%2E")])
def test_write_dot_store_id_keeps_crm_outcome_endpoint(store_id, encoded):
    server = FakeCrmServer()
    record = CallOutcomeRecord("call-1", PHONE, "order_status", "resolved", "Order found.")
    assert asyncio.run(server.provider().record_call_outcome(TENANT, store_id, record))
    assert server.paths == [b"/stores/" + encoded + b"/call-outcomes/call-1"]


@pytest.mark.parametrize("call_id,encoded", [(".", b"%2E"), ("..", b"%2E%2E")])
def test_write_dot_call_id_keeps_crm_outcome_endpoint(call_id, encoded):
    server = FakeCrmServer()
    record = CallOutcomeRecord(call_id, PHONE, "order_status", "resolved", "Order found.")
    assert asyncio.run(server.provider().record_call_outcome(TENANT, "acme-store", record))
    assert server.paths == [b"/stores/acme-store/call-outcomes/" + encoded]
