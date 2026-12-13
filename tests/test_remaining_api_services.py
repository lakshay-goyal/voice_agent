"""Prove tenant guards, transaction ownership and billing views offline; Docker is not needed."""

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api_service.admin import service as admin_service
from services.api_service.billing import service as billing_service
from services.api_service.billing.routes import router as billing_router
from services.api_service.call_jobs import service as call_jobs_service
from services.api_service.call_jobs.routes import router as call_jobs_router
from services.api_service.call_jobs.schemas import CallJobCreate
from services.api_service.campaigns.routes import router as campaigns_router
from services.api_service.dependencies import (
    TenantContext,
    get_database,
    get_settings_from_app,
    require_tenant,
    require_writer,
)
from services.api_service.transfers import service as transfers_service
from services.api_service.transfers.routes import router as transfers_router
from services.api_service.transfers.schemas import TransferDestinationCreate

TENANT_ID = UUID("00000000-0000-0000-0000-000000000002")
RESOURCE_ID = UUID("44444444-4444-4444-4444-444444444444")


class FakeDatabase:
    """Record tenant parameters and transaction boundaries without infrastructure."""

    def __init__(self):
        self.calls = []
        self.connection = object()

    @asynccontextmanager
    async def transaction(self):
        self.calls.append("begin")
        try:
            yield self.connection
        except Exception:
            self.calls.append("rollback")
            raise
        else:
            self.calls.append("commit")

    async def fetchrow(self, query, *arguments):
        self.calls.append((query, arguments))
        return None

    async def fetchval(self, query, *arguments):
        self.calls.append((query, arguments))
        return None

    async def fetch(self, query, *arguments):
        self.calls.append((query, arguments))
        return []


def make_client(database):
    app = FastAPI()
    for router in (billing_router, call_jobs_router, campaigns_router, transfers_router):
        app.include_router(router)
    tenant = TenantContext(tenant_id=TENANT_ID, role="owner")
    app.dependency_overrides[require_tenant] = lambda: tenant
    app.dependency_overrides[require_writer] = lambda: tenant
    app.dependency_overrides[get_database] = lambda: database
    app.dependency_overrides[get_settings_from_app] = lambda: SimpleNamespace(service_name="test-api")
    return TestClient(app)


@pytest.mark.parametrize(
    ("path", "detail"),
    [
        (f"/api/invoices/{RESOURCE_ID}", "Invoice not found"),
        (f"/api/campaigns/{RESOURCE_ID}", "Campaign not found"),
        (f"/api/calls/{RESOURCE_ID}/transfers", "Call not found"),
    ],
)
def test_missing_or_other_tenant_resource_returns_404_before_child_queries(path, detail):
    database = FakeDatabase()
    response = make_client(database).get(path)
    assert response.status_code == 404
    assert response.json() == {"detail": detail}
    assert len(database.calls) == 1
    query, arguments = database.calls[0]
    assert "tenant_id = $1" in query
    assert arguments == (TENANT_ID, RESOURCE_ID)


def test_call_job_rejects_customer_before_opening_transaction():
    database = FakeDatabase()
    response = make_client(database).post(
        "/api/call-jobs", json={"customer_id": str(RESOURCE_ID), "reason": "Reminder"}
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "Customer not found"}
    assert len(database.calls) == 1
    assert database.calls[0][1] == (TENANT_ID, RESOURCE_ID)


def test_call_job_config_guard_returns_existing_http_error(monkeypatch):
    async def existing_customer(database, tenant_id, customer_id):
        assert tenant_id == TENANT_ID
        return {"id": customer_id}

    monkeypatch.setattr(call_jobs_service.customers_repository, "get_tenant_customer", existing_customer)
    database = FakeDatabase()
    response = make_client(database).post(
        "/api/call-jobs",
        json={"customer_id": str(RESOURCE_ID), "agent_config_id": str(RESOURCE_ID), "reason": "Reminder"},
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "Agent config not found"}
    assert len(database.calls) == 1
    assert database.calls[0][1] == (TENANT_ID, RESOURCE_ID)


def test_scheduling_receives_tenant_and_existing_transaction(monkeypatch):
    database = FakeDatabase()
    body = CallJobCreate(customer_id=RESOURCE_ID, reason="Reminder", idempotency_key="same-request")

    async def existing_customer(database, tenant_id, customer_id):
        assert (tenant_id, customer_id) == (TENANT_ID, RESOURCE_ID)
        return {"id": customer_id}

    async def schedule(connection, request):
        assert database.calls == ["begin"]
        assert connection is database.connection
        assert request.tenant_id == str(TENANT_ID)
        assert request.idempotency_key == "same-request"
        assert request.source_service == "test-api"
        return {"id": RESOURCE_ID}

    monkeypatch.setattr(call_jobs_service.customers_repository, "get_tenant_customer", existing_customer)
    monkeypatch.setattr(call_jobs_service, "schedule_call_job", schedule)
    result = asyncio.run(call_jobs_service.create_call_job(database, TENANT_ID, body, "test-api"))
    assert result == {"id": RESOURCE_ID}
    assert database.calls == ["begin", "commit"]


def test_duplicate_destination_rolls_back_default_change_and_maps_409(monkeypatch):
    database = FakeDatabase()

    async def clear_default(connection, tenant_id):
        assert connection is database.connection
        assert tenant_id == TENANT_ID
        database.calls.append("clear-default")

    async def duplicate_destination(connection, tenant_id, name, phone_number, is_default):
        assert connection is database.connection
        assert tenant_id == TENANT_ID
        database.calls.append("insert-destination")
        raise asyncpg.UniqueViolationError("duplicate")

    monkeypatch.setattr(transfers_service.repository, "clear_default_destination", clear_default)
    monkeypatch.setattr(transfers_service.repository, "insert_destination", duplicate_destination)
    response = make_client(database).post(
        "/api/transfer-destinations",
        json={"name": "Support", "phone_number": "+15559990001", "is_default": True},
    )
    assert response.status_code == 409
    assert response.json() == {"detail": "This number is already an approved destination"}
    assert database.calls == ["begin", "clear-default", "insert-destination", "rollback"]


def test_destination_creation_commits_before_returning(monkeypatch):
    database = FakeDatabase()
    body = TransferDestinationCreate(name="Support", phone_number="+15559990001")

    async def insert_destination(connection, tenant_id, name, phone_number, is_default):
        assert connection is database.connection
        assert (tenant_id, name, phone_number, is_default) == (TENANT_ID, "Support", "+15559990001", False)
        return {"id": RESOURCE_ID}

    monkeypatch.setattr(transfers_service.repository, "insert_destination", insert_destination)
    assert asyncio.run(transfers_service.create_transfer_destination(database, TENANT_ID, body)) == {
        "id": RESOURCE_ID
    }
    assert database.calls == ["begin", "commit"]


def test_invoice_detail_preserves_decimal_values_and_read_order(monkeypatch):
    calls = []

    async def invoice(database, tenant_id, invoice_id):
        calls.append(("invoice", tenant_id, invoice_id))
        return {"id": invoice_id, "subtotal": Decimal("1.230000")}

    async def lines(database, tenant_id, invoice_id):
        calls.append(("lines", tenant_id, invoice_id))
        return [{"amount": Decimal("1.230000")}]

    async def payments(database, tenant_id, invoice_id, status, limit):
        calls.append(("payments", tenant_id, invoice_id))
        assert (status, limit) == (None, 50)
        return [{"amount": Decimal("1.230000")}]

    monkeypatch.setattr(billing_service.repository, "get_invoice", invoice)
    monkeypatch.setattr(billing_service.repository, "list_invoice_lines", lines)
    monkeypatch.setattr(billing_service.repository, "list_payments", payments)
    result = asyncio.run(billing_service.get_invoice(FakeDatabase(), TENANT_ID, RESOURCE_ID))
    assert (
        result["subtotal"]
        == result["lines"][0]["amount"]
        == result["payments"][0]["amount"]
        == Decimal("1.230000")
    )
    assert calls == [(operation, TENANT_ID, RESOURCE_ID) for operation in ("invoice", "lines", "payments")]


def test_accrued_service_preserves_currency_strings_and_utc_period(monkeypatch):
    calls = []
    period_start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    period_end = datetime(2026, 12, 1, tzinfo=timezone.utc)

    async def invoices(database, tenant_id, status, limit):
        calls.append("invoices")
        assert (tenant_id, status, limit) == (TENANT_ID, "open", 50)
        return [
            {
                "id": RESOURCE_ID,
                "period_start": period_start,
                "period_end": period_end,
                "subtotal": Decimal("1.230000"),
                "line_count": 1,
                "currency": "USD",
            }
        ]

    async def usage(database, tenant_id, start, end):
        calls.append("usage")
        assert (tenant_id, start, end) == (TENANT_ID, period_start, period_end)
        return [
            {
                "usage_type": "tool_call",
                "currency": "EUR",
                "records": 1,
                "total_quantity": Decimal("1"),
                "total_cost": Decimal("0.010000"),
            }
        ]

    monkeypatch.setattr(
        billing_service, "billing_period_for", lambda now: SimpleNamespace(start=period_start, end=period_end)
    )
    monkeypatch.setattr(billing_service.repository, "list_invoices", invoices)
    monkeypatch.setattr(billing_service.repository, "summarize_usage_between", usage)
    result = asyncio.run(billing_service.accrued_charges(FakeDatabase(), TENANT_ID))
    assert calls == ["invoices", "usage"]
    assert result["accrued"] == [{"currency": "USD", "amount": "1.230000"}]
    assert result["usage_this_period"][0]["total_cost"] == "0.010000"


def test_admin_summary_keeps_existing_numeric_money_shape(monkeypatch):
    async def usage(database, tenant_id):
        assert tenant_id == TENANT_ID
        return [
            {
                "usage_type": "voice_seconds",
                "records": 1,
                "total_quantity": Decimal("10.5"),
                "total_cost": Decimal("0.100001"),
            },
            {"usage_type": "tool_call", "records": 0, "total_quantity": None, "total_cost": None},
        ]

    monkeypatch.setattr(admin_service.repository, "summarize_usage_by_type", usage)
    result = asyncio.run(admin_service.usage_summary(FakeDatabase(), TENANT_ID))
    assert result == {
        "tenant_id": str(TENANT_ID),
        "by_type": [
            {"usage_type": "voice_seconds", "records": 1, "total_quantity": 10.5, "total_cost": 0.100001},
            {"usage_type": "tool_call", "records": 0, "total_quantity": 0.0, "total_cost": 0.0},
        ],
        "total_cost": 0.100001,
    }
