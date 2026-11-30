"""
Business dashboard API (workflow step 32): call history with summary / intent /
resolution / cost, call detail, usage ledger and accrued charges.

No database: the routes run in a tiny FastAPI app whose database is a fake that
answers by table name and remembers every query, so we can check that EVERY
query is scoped to the caller's tenant.
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api_service.billing.accrued import build_accrued_charges, sum_by_currency
from services.api_service.billing.routes import router as billing_router
from services.api_service.calls.routes import router as calls_router
from services.api_service.dependencies import (
    TenantContext,
    get_database,
    require_tenant,
)

ACME_TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
CALL_ID = UUID("44444444-4444-4444-4444-444444444444")
NOVEMBER = datetime(2026, 11, 1, tzinfo=timezone.utc)
DECEMBER = datetime(2026, 12, 1, tzinfo=timezone.utc)

CALL_ROW = {
    "id": CALL_ID,
    "status": "finalized",
    "direction": "inbound",
    "customer_name": "Ada",
    "summary": "Asked where order 1001 is",
    "intent": "order_status",
    "resolution_status": "resolved",
    "tool_count": 2,
    "usage_cost": Decimal("0.062000"),
    "usage_currency": "USD",
}
OPEN_INVOICE_ROW = {
    "id": UUID("55555555-5555-5555-5555-555555555555"),
    "period_start": NOVEMBER,
    "period_end": DECEMBER,
    "status": "open",
    "subtotal": Decimal("1.250000"),
    "total_amount": None,
    "line_count": 9,
    "currency": "USD",
}
USAGE_SUMMARY_ROW = {
    "usage_type": "tool_call",
    "currency": "USD",
    "records": 3,
    "total_quantity": Decimal(3),
    "total_cost": Decimal("0.030000"),
}


class FakeDatabase:
    """Returns canned rows per table and records (query, args) of every call."""

    def __init__(self, call_exists: bool = True):
        self.call_exists = call_exists
        self.queries: list[tuple[str, tuple]] = []

    async def fetchrow(self, query: str, *args):
        self.queries.append((query, args))
        return CALL_ROW if self.call_exists else None

    async def fetch(self, query: str, *args):
        self.queries.append((query, args))
        if "FROM invoices" in query:
            return [OPEN_INVOICE_ROW]
        if "GROUP BY usage_type" in query:
            return [USAGE_SUMMARY_ROW]
        if "FROM calls" in query:
            return [CALL_ROW]
        if "FROM call_artifacts" in query:
            return [{"id": "a-1", "kind": "transcript", "storage_key": "tenants/x/calls/y/transcript.txt"}]
        return []


@pytest.fixture()
def fake_database():
    return FakeDatabase()


def make_client(database: FakeDatabase) -> TestClient:
    app = FastAPI()
    app.include_router(calls_router)
    app.include_router(billing_router)
    app.dependency_overrides[require_tenant] = lambda: TenantContext(tenant_id=ACME_TENANT_ID, role="viewer")
    app.dependency_overrides[get_database] = lambda: database
    return TestClient(app)


def assert_every_query_is_tenant_scoped(database: FakeDatabase):
    assert database.queries, "expected at least one query"
    for query, args in database.queries:
        assert "tenant_id = $1" in query, query
        assert args[0] == ACME_TENANT_ID


def test_call_history_has_summary_intent_resolution_tools_and_cost(fake_database):
    response = make_client(fake_database).get("/api/calls?limit=5")

    assert response.status_code == 200
    call = response.json()[0]
    for field in ("summary", "intent", "resolution_status", "tool_count", "usage_cost", "customer_name"):
        assert field in call
    assert_every_query_is_tenant_scoped(fake_database)


def test_call_detail_includes_conversation_tools_artifacts_and_usage(fake_database):
    response = make_client(fake_database).get(f"/api/calls/{CALL_ID}")

    assert response.status_code == 200
    body = response.json()
    for field in ("messages", "tool_invocations", "artifacts", "usage", "intent", "usage_cost"):
        assert field in body
    assert body["artifacts"][0]["kind"] == "transcript"
    assert_every_query_is_tenant_scoped(fake_database)


def test_unknown_call_answers_404():
    response = make_client(FakeDatabase(call_exists=False)).get(f"/api/calls/{CALL_ID}")
    assert response.status_code == 404


def test_viewer_can_read_usage_and_accrued_charges(fake_database):
    client = make_client(fake_database)

    usage_response = client.get(f"/api/usage?limit=10&call_id={CALL_ID}")
    accrued_response = client.get("/api/billing/accrued")

    assert usage_response.status_code == 200
    assert accrued_response.status_code == 200
    assert accrued_response.json()["accrued"] == [{"currency": "USD", "amount": "1.250000"}]
    assert_every_query_is_tenant_scoped(fake_database)


def test_sum_by_currency_never_mixes_currencies():
    rows = [
        {"currency": "USD", "subtotal": Decimal("1.10")},
        {"currency": "EUR", "subtotal": Decimal("2.00")},
        {"currency": "USD", "subtotal": Decimal("0.15")},
        {"currency": "USD", "subtotal": None},
    ]
    assert sum_by_currency(rows, "subtotal") == [
        {"currency": "EUR", "amount": "2.00"},
        {"currency": "USD", "amount": "1.25"},
    ]


def test_build_accrued_charges_uses_decimal_strings():
    result = build_accrued_charges(NOVEMBER, DECEMBER, [OPEN_INVOICE_ROW], [USAGE_SUMMARY_ROW])

    assert result["period_start"] == "2026-11-01T00:00:00+00:00"
    assert result["open_invoices"][0]["subtotal"] == "1.250000"
    assert result["open_invoices"][0]["line_count"] == 9
    assert result["usage_this_period"] == [
        {
            "usage_type": "tool_call",
            "currency": "USD",
            "records": 3,
            "total_quantity": "3",
            "total_cost": "0.030000",
        }
    ]
    assert build_accrued_charges(NOVEMBER, DECEMBER, [], [])["accrued"] == []
