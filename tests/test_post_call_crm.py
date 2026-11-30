"""
Tests for the CRM updater (workflow step 25): factory, in-memory version and the HTTP
version against the real commerce-mock routes (in-process, no Docker).
"""

import asyncio

import httpx
import pytest
from fastapi import FastAPI

from services.commerce_mock.routes import router as commerce_mock_router
from services.commerce_mock.store_data import StoreData
from services.post_call_processor.crm import CallOutcomeRecord, CrmUnavailableError, create_crm_updater
from services.post_call_processor.crm.disabled_updater import DisabledCrmUpdater
from services.post_call_processor.crm.in_memory_updater import InMemoryCrmUpdater
from services.post_call_processor.crm.mock_http_updater import MockHttpCrmUpdater, build_crm_idempotency_key
from shared.config import Settings

ACME_TENANT_ID = "00000000-0000-0000-0000-000000000001"
ALICE_PHONE = "+15550000001"  # a customer of acme-store in the fake store


def run(coroutine):
    return asyncio.run(coroutine)


def record(call_id="call-1", phone=ALICE_PHONE, resolution_status="resolved") -> CallOutcomeRecord:
    return CallOutcomeRecord(
        call_id=call_id,
        customer_phone=phone,
        intent="order_status",
        resolution_status=resolution_status,
        summary="Asked where the order is.",
    )


# ----- factory -----


def test_factory_picks_the_configured_updater():
    http_updater = create_crm_updater(Settings(crm_provider="mock_http", crm_base_url="http://crm:8130/"))
    assert isinstance(http_updater, MockHttpCrmUpdater)
    assert http_updater.base_url == "http://crm:8130"
    assert isinstance(create_crm_updater(Settings(crm_provider="memory")), InMemoryCrmUpdater)
    assert isinstance(create_crm_updater(Settings(crm_provider="disabled")), DisabledCrmUpdater)


def test_factory_rejects_unknown_provider():
    with pytest.raises(ValueError):
        create_crm_updater(Settings(crm_provider="salesforce-typo"))


# ----- simple versions -----


def test_in_memory_updater_keeps_one_entry_per_call():
    updater = InMemoryCrmUpdater()
    assert run(updater.record_call_outcome(ACME_TENANT_ID, "acme-store", record())) is True
    assert run(
        updater.record_call_outcome(ACME_TENANT_ID, "acme-store", record(resolution_status="unresolved"))
    )
    assert len(updater.records_by_store["acme-store"]) == 1
    assert updater.records_by_store["acme-store"]["call-1"].resolution_status == "unresolved"


def test_disabled_updater_never_updates():
    assert run(DisabledCrmUpdater().record_call_outcome(ACME_TENANT_ID, "acme-store", record())) is False


# ----- HTTP updater against the commerce-mock CRM API -----


def make_http_updater() -> tuple[MockHttpCrmUpdater, StoreData]:
    app = FastAPI()
    app.include_router(commerce_mock_router)
    store_data = StoreData()
    app.state.store_data = store_data
    return MockHttpCrmUpdater("http://commerce-mock", transport=httpx.ASGITransport(app=app)), store_data


def test_http_updater_records_the_outcome_once_per_call():
    updater, store_data = make_http_updater()
    assert run(updater.record_call_outcome(ACME_TENANT_ID, "acme-store", record())) is True
    # A retried event sends the same call again: still one entry.
    assert run(updater.record_call_outcome(ACME_TENANT_ID, "acme-store", record())) is True

    outcomes = store_data.list_call_outcomes("acme-store", ALICE_PHONE)
    assert len(outcomes) == 1
    assert outcomes[0]["call_id"] == "call-1"
    assert outcomes[0]["intent"] == "order_status"


def test_http_updater_returns_false_for_unknown_customer_or_store():
    updater, _ = make_http_updater()
    assert (
        run(updater.record_call_outcome(ACME_TENANT_ID, "acme-store", record(phone="+19999999999"))) is False
    )
    assert run(updater.record_call_outcome(ACME_TENANT_ID, "no-such-store", record())) is False
    # A globex customer is not visible through the acme store.
    assert (
        run(updater.record_call_outcome(ACME_TENANT_ID, "acme-store", record(phone="+15550200001"))) is False
    )


def test_http_updater_raises_when_crm_is_down():
    def always_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    updater = MockHttpCrmUpdater("http://down", transport=httpx.MockTransport(always_fail))
    with pytest.raises(CrmUnavailableError):
        run(updater.record_call_outcome(ACME_TENANT_ID, "acme-store", record()))


def test_http_updater_raises_on_server_error_and_sends_idempotency_key():
    seen_headers = {}

    def server_error(request: httpx.Request) -> httpx.Response:
        seen_headers.update(request.headers)
        return httpx.Response(503)

    updater = MockHttpCrmUpdater("http://crm", transport=httpx.MockTransport(server_error))
    with pytest.raises(CrmUnavailableError):
        run(updater.record_call_outcome(ACME_TENANT_ID, "acme-store", record(call_id="call-7")))
    assert seen_headers["idempotency-key"] == build_crm_idempotency_key("call-7") == "crm:call-7"


def test_http_updater_does_not_retry_a_rejected_request():
    # A provider summary longer than the CRM accepts -> 422. Retrying the same body can never
    # succeed and would dead-letter the whole post-call step (no summary, no alert, no callback).
    updater, store_data = make_http_updater()
    too_long = CallOutcomeRecord(
        call_id="call-9",
        customer_phone=ALICE_PHONE,
        intent="other",
        resolution_status="resolved",
        summary="x" * 5000,
    )
    assert run(updater.record_call_outcome(ACME_TENANT_ID, "acme-store", too_long)) is False
    assert store_data.list_call_outcomes("acme-store", ALICE_PHONE) == []


def test_http_updater_retries_when_the_crm_asks_to_slow_down():
    updater = MockHttpCrmUpdater(
        "http://crm", transport=httpx.MockTransport(lambda request: httpx.Response(429))
    )
    with pytest.raises(CrmUnavailableError):
        run(updater.record_call_outcome(ACME_TENANT_ID, "acme-store", record()))
