"""Prove the billing composition root exposes authenticated jobs without coupling usage to HTTP; no Docker."""

import os
from copy import deepcopy
from types import SimpleNamespace

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.billing import main
from services.billing.consumer import BillingConsumer
from services.billing.schemas import CloseBillingPeriodSummary, ReconcilePaymentsSummary
from shared.events import EventType
from shared.security import internal_auth


class FakeBillingJobs:
    """Keep observable invoice/payment state while testing HTTP request and response mapping."""

    def __init__(self):
        self.invoices = {"previous-period": "open", "current-period": "open"}
        self.payments = {"pending-acme": "pending", "pending-globex": "pending"}

    async def close_billing_period(self, force_current_period):
        eligible = ["previous-period"]
        if force_current_period:
            eligible.append("current-period")
        finalized = 0
        for invoice_id in eligible:
            if self.invoices[invoice_id] == "open":
                self.invoices[invoice_id] = "paid"
                finalized += 1
        return CloseBillingPeriodSummary(invoices_finalized=finalized, payments_succeeded=finalized)

    async def reconcile_payments(self):
        reconciled = 0
        for payment_id, status in self.payments.items():
            if status == "pending":
                self.payments[payment_id] = "succeeded"
                reconciled += 1
        return ReconcilePaymentsSummary(payments_checked=reconciled, payments_succeeded=reconciled)


def test_usage_consumer_does_not_need_a_payment_provider_or_http_router():
    settings = SimpleNamespace(service_name="billing")
    consumer = BillingConsumer(object(), object(), settings)

    assert consumer.interested_event_types == {EventType.USAGE_RECORDED}
    assert not hasattr(consumer, "http_router")
    assert not hasattr(consumer, "invoice_closer")


def test_composed_jobs_preserve_authentication_paths_and_response_bodies(monkeypatch):
    settings = SimpleNamespace(service_name="billing", internal_api_token="internal-test-token")
    monkeypatch.setattr(main, "create_payment_provider", lambda settings: object())
    monkeypatch.setattr(internal_auth, "get_settings", lambda: settings)
    worker = main.create_billing_worker(object(), object(), settings)
    jobs = FakeBillingJobs()
    monkeypatch.setattr(worker.invoice_closer, "close_billing_period", jobs.close_billing_period)
    monkeypatch.setattr(worker.invoice_closer.payment_charger, "reconcile_payments", jobs.reconcile_payments)
    app = FastAPI()
    app.include_router(worker.http_router)

    with TestClient(app) as client:
        initial_invoices = deepcopy(jobs.invoices)
        initial_payments = deepcopy(jobs.payments)
        for path in ["/jobs/close-billing-period", "/jobs/reconcile-payments"]:
            denied = client.post(path)
            assert denied.status_code == 401
            assert denied.json() == {"detail": "Invalid internal token"}
        assert jobs.invoices == initial_invoices
        assert jobs.payments == initial_payments

        headers = {"X-Internal-Token": "internal-test-token"}
        invalid = client.post(
            "/jobs/close-billing-period", headers=headers, json={"force_current_period": []}
        )
        assert invalid.status_code == 422
        assert invalid.json()["detail"][0]["loc"] == ["body", "force_current_period"]
        assert jobs.invoices == initial_invoices

        close_response = client.post("/jobs/close-billing-period", headers=headers)
        assert close_response.status_code == 200
        assert (
            close_response.json()
            == CloseBillingPeriodSummary(invoices_finalized=1, payments_succeeded=1).model_dump()
        )
        assert jobs.invoices == {"previous-period": "paid", "current-period": "open"}

        forced_response = client.post(
            "/jobs/close-billing-period", headers=headers, json={"force_current_period": True}
        )
        assert forced_response.status_code == 200
        assert (
            forced_response.json()
            == CloseBillingPeriodSummary(invoices_finalized=1, payments_succeeded=1).model_dump()
        )
        assert jobs.invoices == {"previous-period": "paid", "current-period": "paid"}
        settled_invoices = deepcopy(jobs.invoices)
        assert (
            client.post("/jobs/close-billing-period", headers=headers).json()
            == CloseBillingPeriodSummary().model_dump()
        )
        assert jobs.invoices == settled_invoices

        reconcile_response = client.post("/jobs/reconcile-payments", headers=headers)
        assert reconcile_response.status_code == 200
        assert (
            reconcile_response.json()
            == ReconcilePaymentsSummary(payments_checked=2, payments_succeeded=2).model_dump()
        )
        assert jobs.payments == {"pending-acme": "succeeded", "pending-globex": "succeeded"}
        settled_payments = deepcopy(jobs.payments)
        assert (
            client.post("/jobs/reconcile-payments", headers=headers).json()
            == ReconcilePaymentsSummary().model_dump()
        )
        assert jobs.payments == settled_payments
