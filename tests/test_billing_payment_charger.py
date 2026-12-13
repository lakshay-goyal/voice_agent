"""Prove billing transactions, settlement state and idempotent retries; no Docker."""

import asyncio
import os
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from services.billing import invoicing, repository
from services.billing.invoicing import InvoiceCloser
from services.billing.payments import settlement
from services.billing.payments.base import PaymentResult
from services.billing.payments.payment_charger import PaymentCharger, PaymentToCharge
from shared.events import EventType
from shared.tenancy import DEFAULT_TENANT_ID

INVOICE_ID = "11111111-1111-1111-1111-111111111111"
PAYMENT_ID = "22222222-2222-2222-2222-222222222222"
OTHER_TENANT_ID = "00000000-0000-0000-0000-000000000002"
SETTINGS = SimpleNamespace(service_name="billing")


class FakeDatabase:
    """Keep payment, invoice and outbox changes invisible until their transaction commits."""

    def __init__(self):
        self.committed = {
            "payment": {
                "id": PAYMENT_ID,
                "tenant_id": DEFAULT_TENANT_ID,
                "invoice_id": INVOICE_ID,
                "amount": Decimal("12.340000"),
                "currency": "USD",
                "status": "pending",
                "provider_payment_id": None,
                "error": None,
                "idempotency_key": f"invoice:{INVOICE_ID}",
            },
            "invoice": {
                "id": INVOICE_ID,
                "tenant_id": DEFAULT_TENANT_ID,
                "currency": "USD",
                "status": "finalized",
                "period_start": datetime(2026, 10, 1, tzinfo=timezone.utc),
                "period_end": datetime(2026, 11, 1, tzinfo=timezone.utc),
            },
            "outbox": [],
        }
        self.pending = None
        self.accounts = {DEFAULT_TENANT_ID: "acct_acme"}

    @property
    def state(self):
        return self.committed if self.pending is None else self.pending

    @asynccontextmanager
    async def transaction(self):
        assert self.pending is None
        self.pending = deepcopy(self.committed)
        try:
            yield self
            self.committed = self.pending
        finally:
            self.pending = None


class FakePaymentProvider:
    """Represent external charges by immutable idempotency key, outside database transactions."""

    def __init__(self, database, result):
        self.database = database
        self.result = result
        self.charges = {}

    async def charge(self, idempotency_key, **charge):
        assert self.database.pending is None
        if idempotency_key in self.charges:
            assert self.charges[idempotency_key] == charge
        else:
            self.charges[idempotency_key] = charge
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.fixture
def payment_database(monkeypatch):
    database = FakeDatabase()

    def payment_for(tenant_id, payment_id):
        payment = database.state["payment"]
        if payment and (payment["tenant_id"], payment["id"]) == (tenant_id, payment_id):
            return payment
        return None

    async def record_attempt(connection, tenant_id, payment_id):
        # Retry bookkeeping is outside these settlement behavior tests.
        pass

    async def get_account(connection, tenant_id):
        return database.accounts.get(tenant_id)

    async def set_provider_id(connection, tenant_id, payment_id, provider_id):
        payment = payment_for(tenant_id, payment_id)
        if payment and provider_id:
            payment["provider_payment_id"] = provider_id

    async def lock_payment(connection, tenant_id, payment_id):
        payment = payment_for(tenant_id, payment_id)
        return dict(payment) if payment else None

    async def update_payment(connection, tenant_id, payment_id, status, provider_id, error):
        payment = payment_for(tenant_id, payment_id)
        if payment:
            payment.update(
                status=status, provider_payment_id=provider_id or payment["provider_payment_id"], error=error
            )

    async def set_invoice_status(connection, tenant_id, invoice_id, status):
        invoice = database.state["invoice"]
        if (invoice["tenant_id"], invoice["id"]) == (tenant_id, invoice_id):
            invoice["status"] = status

    async def save_event(connection, event):
        database.state["outbox"].append(event)

    for name, replacement in {
        "record_payment_attempt": record_attempt,
        "get_payment_account_id": get_account,
        "set_provider_payment_id": set_provider_id,
        "lock_payment": lock_payment,
        "update_payment_result": update_payment,
        "set_invoice_status": set_invoice_status,
    }.items():
        monkeypatch.setattr(repository, name, replacement)
    monkeypatch.setattr(settlement, "save_event_to_outbox", save_event)
    monkeypatch.setattr(invoicing, "save_event_to_outbox", save_event)
    return database


def pending_payment(tenant_id=DEFAULT_TENANT_ID):
    return PaymentToCharge(
        PAYMENT_ID,
        tenant_id,
        INVOICE_ID,
        Decimal("12.340000"),
        "USD",
        f"invoice:{INVOICE_ID}",
        "initiated-event",
    )


@pytest.mark.parametrize("status, invoice_status", [("succeeded", "paid"), ("failed", "payment_failed")])
def test_charge_preserves_money_tenant_causation_and_settlement_state(
    payment_database, status, invoice_status
):
    database = payment_database
    provider = FakePaymentProvider(database, PaymentResult(status, "provider-payment"))

    assert asyncio.run(PaymentCharger(database, provider, SETTINGS).charge(pending_payment())) == status

    assert provider.charges == {
        f"invoice:{INVOICE_ID}": {
            "account_id": "acct_acme",
            "amount": Decimal("12.340000"),
            "currency": "USD",
            "description": f"Invoice {INVOICE_ID}",
        }
    }
    assert database.committed["payment"]["status"] == status
    assert database.committed["payment"]["provider_payment_id"] == "provider-payment"
    assert database.committed["invoice"]["status"] == invoice_status
    (event,) = database.committed["outbox"]
    assert event.event_type == f"payment.{status}"
    assert event.tenant_id == DEFAULT_TENANT_ID
    assert event.causation_id == "initiated-event"
    assert event.source_service == "billing"
    assert event.payload == {
        "payment_id": PAYMENT_ID,
        "invoice_id": INVOICE_ID,
        "amount": "12.340000",
        "currency": "USD",
        "provider_payment_id": "provider-payment",
    }


@pytest.mark.parametrize(
    "result, outcome, provider_id",
    [
        (PaymentResult("pending", "provider-pending"), "pending", "provider-pending"),
        (TimeoutError("uncertain result"), "provider_error", None),
    ],
)
def test_uncertain_charge_keeps_invoice_and_payment_pending(payment_database, result, outcome, provider_id):
    database = payment_database
    provider = FakePaymentProvider(database, result)

    assert asyncio.run(PaymentCharger(database, provider, SETTINGS).charge(pending_payment())) == outcome

    assert database.committed["payment"]["status"] == "pending"
    assert database.committed["payment"]["provider_payment_id"] == provider_id
    assert database.committed["invoice"]["status"] == "finalized"
    assert database.committed["outbox"] == []


def test_missing_tenant_account_does_not_charge_another_tenants_account(payment_database):
    database = payment_database
    database.committed["payment"]["tenant_id"] = OTHER_TENANT_ID
    database.committed["invoice"]["tenant_id"] = OTHER_TENANT_ID
    provider = FakePaymentProvider(database, PaymentResult("succeeded", "wrong-account"))

    assert (
        asyncio.run(PaymentCharger(database, provider, SETTINGS).charge(pending_payment(OTHER_TENANT_ID)))
        == "failed"
    )

    assert provider.charges == {}
    assert database.committed["payment"]["status"] == "failed"
    assert database.committed["invoice"]["status"] == "payment_failed"
    (event,) = database.committed["outbox"]
    assert event.tenant_id == OTHER_TENANT_ID
    assert event.payload["error"] == "no_payment_account"
    assert database.accounts == {DEFAULT_TENANT_ID: "acct_acme"}


def test_duplicate_and_late_failure_preserve_successful_settlement(payment_database):
    database = payment_database
    provider = FakePaymentProvider(database, PaymentResult("succeeded", "provider-payment"))
    charger = PaymentCharger(database, provider, SETTINGS)
    assert asyncio.run(charger.charge(pending_payment())) == "succeeded"
    settled_state = deepcopy(database.committed)
    external_charges = deepcopy(provider.charges)

    assert asyncio.run(charger.charge(pending_payment())) == "already_settled"
    provider.result = PaymentResult("failed", "provider-payment", "late failure")
    assert asyncio.run(charger.charge(pending_payment())) == "already_settled"

    assert database.committed == settled_state
    assert provider.charges == external_charges


def test_reconciliation_reuses_stored_key_and_recovers_an_uncertain_charge(payment_database, monkeypatch):
    database = payment_database
    database.committed["payment"]["idempotency_key"] = "original-stored-key"

    async def stale_payments(connection, older_than_seconds, limit):
        payment = database.committed["payment"]
        return [dict(payment)] if payment["status"] == "pending" else []

    monkeypatch.setattr(repository, "list_stale_pending_payments", stale_payments)
    provider = FakePaymentProvider(database, TimeoutError("try again later"))
    closer = InvoiceCloser(database, provider, SETTINGS)
    summary = asyncio.run(closer.reconcile_payments())
    assert summary.model_dump() == {
        "payments_checked": 1,
        "payments_succeeded": 0,
        "payments_failed": 0,
        "payments_still_pending": 1,
    }
    uncertain_charge = deepcopy(provider.charges)
    assert set(uncertain_charge) == {"original-stored-key"}
    assert database.committed["payment"]["status"] == "pending"

    provider.result = PaymentResult("succeeded", "provider-payment")
    recovered = asyncio.run(closer.reconcile_payments())
    assert recovered.payments_succeeded == 1
    assert database.committed["payment"]["status"] == "succeeded"
    assert database.committed["invoice"]["status"] == "paid"
    assert provider.charges == uncertain_charge
    (event,) = database.committed["outbox"]
    assert event.causation_id is None
    settled_state = deepcopy(database.committed)
    assert asyncio.run(closer.reconcile_payments()).payments_checked == 0
    assert database.committed == settled_state


def test_close_commits_invoice_and_initiated_event_before_provider_call(payment_database, monkeypatch):
    database = payment_database
    database.committed["invoice"]["status"] = "open"
    database.committed["payment"] = None

    async def ready_invoices(connection, period_ended_before):
        invoice = database.committed["invoice"]
        return [dict(invoice)] if invoice["status"] == "open" else []

    async def open_invoice(connection, tenant_id, invoice_id):
        invoice = database.state["invoice"]
        if (invoice["tenant_id"], invoice["id"], invoice["status"]) == (tenant_id, invoice_id, "open"):
            return dict(invoice)
        return None

    async def line_amounts(connection, tenant_id, invoice_id):
        return [Decimal("12.340000")]

    async def finalize_invoice(connection, tenant_id, invoice_id, totals, status):
        database.state["invoice"].update(status=status, total_amount=totals.total_amount)

    async def insert_payment(connection, tenant_id, invoice_id, amount, currency, idempotency_key):
        database.state["payment"] = {
            "id": PAYMENT_ID,
            "tenant_id": tenant_id,
            "invoice_id": invoice_id,
            "amount": amount,
            "currency": currency,
            "status": "pending",
            "idempotency_key": idempotency_key,
            "provider_payment_id": None,
            "error": None,
        }
        return PAYMENT_ID

    for name, replacement in {
        "list_invoices_ready_to_close": ready_invoices,
        "lock_open_invoice": open_invoice,
        "list_line_amounts": line_amounts,
        "finalize_invoice": finalize_invoice,
        "insert_payment": insert_payment,
    }.items():
        monkeypatch.setattr(repository, name, replacement)

    class ProviderAfterInvoiceCommit(FakePaymentProvider):
        """Require the committed invoice and outbox to exist before the external charge."""

        async def charge(self, **arguments):
            assert database.committed["invoice"]["status"] == "finalized"
            assert database.committed["payment"]["status"] == "pending"
            assert [event.event_type for event in database.committed["outbox"]] == [
                EventType.INVOICE_FINALIZED,
                EventType.PAYMENT_INITIATED,
            ]
            return await super().charge(**arguments)

    provider = ProviderAfterInvoiceCommit(database, PaymentResult("succeeded", "provider-payment"))
    closer = InvoiceCloser(database, provider, SETTINGS)
    summary = asyncio.run(closer.close_billing_period(True))

    assert summary.invoices_finalized == 1
    assert summary.payments_succeeded == 1
    assert database.committed["invoice"]["status"] == "paid"
    assert database.committed["invoice"]["total_amount"] == Decimal("12.34")
    assert database.committed["payment"]["idempotency_key"] == f"invoice:{INVOICE_ID}"
    finalized, initiated, succeeded = database.committed["outbox"]
    assert finalized.payload["total_amount"] == "12.34"
    assert initiated.causation_id == finalized.event_id
    assert succeeded.causation_id == initiated.event_id
    settled_state = deepcopy(database.committed)
    assert asyncio.run(closer.close_billing_period(True)).invoices_finalized == 0
    assert database.committed == settled_state
