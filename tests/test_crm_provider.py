"""Prove the shared/crm interface, providers and factory; no Docker or real network needed."""

import asyncio
import json
import os
from dataclasses import FrozenInstanceError, replace
from uuid import UUID

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest
from fastapi import FastAPI

TENANT = UUID("00000000-0000-0000-0000-000000000001")
PHONE = "+15550000001"
STORE = "acme-store"
CUSTOMER = {
    "customer_id": "CUST-1",
    "name": "Alice Johnson",
    "email": "alice@example.com",
    "loyalty_tier": "gold",
}


@pytest.fixture
def crm():
    # Imports happen per test so the red phase proves every row lacks its production seam.
    import shared.crm as package

    return package


def run(coroutine):
    return asyncio.run(coroutine)


def record(crm, **changes):
    return replace(
        crm.CallOutcomeRecord("call-1", PHONE, "order_status", "resolved", "Asked where the order is."),
        **changes,
    )


def contact(crm):
    return crm.CrmContact("CUST-1", "Alice Johnson", "alice@example.com", ("loyalty:gold",), None)


class FakeCrmServer:
    """Receive HTTP requests and serve scripted replies without a network server."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def handle(self, request):
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, type) and issubclass(reply, httpx.HTTPError):
            raise reply(f"unreachable {PHONE} alice@example.com Alice Johnson", request=request)
        if isinstance(reply, httpx.Response):
            return reply
        status, body = reply
        return httpx.Response(status, json=body)

    def provider(self, **kwargs):
        from shared.crm.mock_http_provider import MockHttpCrmProvider

        return MockHttpCrmProvider("http://crm", transport=httpx.MockTransport(self.handle), **kwargs)


def memory(crm):
    from shared.crm.in_memory_provider import InMemoryCrmProvider

    provider = InMemoryCrmProvider()
    provider.add_contact(STORE, PHONE, contact(crm))
    return provider


def commerce():
    from services.commerce_mock.routes import router
    from services.commerce_mock.store_data import StoreData
    from shared.crm.mock_http_provider import MockHttpCrmProvider

    app = FastAPI()
    app.include_router(router)
    data = StoreData()
    app.state.store_data = data
    return MockHttpCrmProvider("http://crm", transport=httpx.ASGITransport(app=app)), data


def test_tp01_public_interface_is_abstract_and_records_are_frozen(crm):
    assert set(crm.__all__) == {
        "CrmProvider",
        "CrmContact",
        "CallOutcomeRecord",
        "CrmUnavailableError",
        "create_crm_provider",
    }
    with pytest.raises(TypeError):
        crm.CrmProvider()
    for value, field in [(contact(crm), "name"), (record(crm), "summary")]:
        with pytest.raises(FrozenInstanceError):
            setattr(value, field, "changed")


@pytest.mark.parametrize(
    "name,expected",
    [
        ("mock_http", "MockHttpCrmProvider"),
        (" Memory ", "InMemoryCrmProvider"),
        ("disabled", "DisabledCrmProvider"),
    ],
)
def test_tp02_factory_selects_provider(crm, name, expected):
    from shared.config import Settings

    provider = crm.create_crm_provider(Settings(crm_provider=name, crm_base_url="http://crm:8130/"))
    assert type(provider).__name__ == expected
    if name == "mock_http":
        assert provider.base_url == "http://crm:8130"


def test_tp03_unknown_provider_lists_allowed_values(crm):
    from shared.config import Settings

    with pytest.raises(ValueError) as error:
        crm.create_crm_provider(Settings(crm_provider="salesforce-typo"))
    assert all(value in str(error.value) for value in ("salesforce-typo", "mock_http", "memory", "disabled"))


def test_tp04_memory_latest_outcome_preserves_first_recorded_order(crm):
    provider = memory(crm)
    assert run(provider.find_contact(TENANT, STORE, PHONE)) == contact(crm)
    for call_id, status in [
        ("call-1", "resolved"),
        ("call-2", "unresolved"),
        ("call-1", "callback_scheduled"),
    ]:
        assert run(
            provider.record_call_outcome(
                TENANT, STORE, record(crm, call_id=call_id, resolution_status=status)
            )
        )
    assert run(provider.find_contact(TENANT, STORE, PHONE)).last_outcome == "unresolved"


def test_tp05_memory_redelivery_replaces_one_record(crm):
    provider = memory(crm)
    for status in ("resolved", "unresolved"):
        assert run(provider.record_call_outcome(TENANT, STORE, record(crm, resolution_status=status)))
    assert provider.records_by_store[STORE] == {"call-1": record(crm, resolution_status="unresolved")}


def test_tp06_memory_unknown_phone_and_wrong_store_are_isolated(crm):
    provider = memory(crm)
    assert run(provider.find_contact(TENANT, "globex-store", PHONE)) is None
    assert not run(provider.record_call_outcome(TENANT, "globex-store", record(crm)))
    assert not run(provider.record_call_outcome(TENANT, STORE, record(crm, customer_phone="+19999999999")))
    assert provider.records_by_store == {}


def test_tp07_memory_outage_raises_for_reads_and_writes(crm):
    provider = memory(crm)
    provider.unavailable = True
    for operation in (
        provider.find_contact(TENANT, STORE, PHONE),
        provider.record_call_outcome(TENANT, STORE, record(crm)),
    ):
        with pytest.raises(crm.CrmUnavailableError):
            run(operation)


def test_tp08_disabled_provider_returns_absence(crm):
    from shared.crm.disabled_provider import DisabledCrmProvider

    provider = DisabledCrmProvider()
    assert run(provider.find_contact(TENANT, STORE, PHONE)) is None
    assert run(provider.record_call_outcome(TENANT, STORE, record(crm))) is False


def test_tp09_http_reads_commerce_contact(crm):
    provider, _ = commerce()
    assert run(provider.find_contact(TENANT, STORE, PHONE)) == contact(crm)


def test_tp10_http_latest_outcome_preserves_first_recorded_order(crm):
    provider, _ = commerce()
    for call_id, status in [
        ("call-1", "resolved"),
        ("call-2", "unresolved"),
        ("call-1", "callback_scheduled"),
    ]:
        assert run(
            provider.record_call_outcome(
                TENANT, STORE, record(crm, call_id=call_id, resolution_status=status)
            )
        )
    assert run(provider.find_contact(TENANT, STORE, PHONE)).last_outcome == "unresolved"


def test_tp11_unknown_contact_avoids_outcomes_read(crm):
    server = FakeCrmServer((404, {}))
    assert run(server.provider().find_contact(TENANT, STORE, PHONE)) is None
    assert [request.url.path for request in server.requests] == ["/stores/acme-store/customers"]


def test_tp12_http_wrong_store_does_not_expose_or_write_contact(crm):
    provider, data = commerce()
    phone = "+15550200001"
    assert run(provider.find_contact(TENANT, STORE, phone)) is None
    assert not run(provider.record_call_outcome(TENANT, STORE, record(crm, customer_phone=phone)))
    assert data.list_call_outcomes(STORE, phone) == []
    assert run(provider.find_contact(TENANT, "globex-store", phone)).external_id == "GX-CUST-1"


@pytest.mark.parametrize("reply", [(503, {}), httpx.ConnectError, httpx.ReadTimeout, (400, {})])
def test_tp13_customer_read_outage_is_unavailable(crm, reply):
    with pytest.raises(crm.CrmUnavailableError):
        run(FakeCrmServer(reply).provider().find_contact(TENANT, STORE, PHONE))


@pytest.mark.parametrize("reply", [(500, {}), httpx.ConnectError, httpx.ReadTimeout])
def test_tp14_outcomes_read_outage_is_unavailable(crm, reply):
    with pytest.raises(crm.CrmUnavailableError):
        run(FakeCrmServer((200, CUSTOMER), reply).provider().find_contact(TENANT, STORE, PHONE))


@pytest.mark.parametrize(
    "replies",
    [
        [httpx.Response(200, text="<html>")],
        [(200, "<html>")],
        [(200, {})],
        [(200, [])],
        [(200, {"customer_id": 1})],
        [(200, CUSTOMER), (200, {"call_outcomes": "x"})],
        [(200, CUSTOMER), (200, {"call_outcomes": [{"call_id": "c"}]})],
    ],
)
def test_tp15_malformed_customer_or_outcomes_is_unavailable(crm, replies):
    with pytest.raises(crm.CrmUnavailableError):
        run(FakeCrmServer(*replies).provider().find_contact(TENANT, STORE, PHONE))


def test_tp16_http_redelivery_is_idempotent_and_request_has_contract_shape(crm):
    provider, data = commerce()
    for _ in range(2):
        assert run(provider.record_call_outcome(TENANT, STORE, record(crm)))
    assert len(data.list_call_outcomes(STORE, PHONE)) == 1
    server = FakeCrmServer((201, {}))
    assert run(server.provider().record_call_outcome(TENANT, STORE, record(crm)))
    request = server.requests[0]
    assert request.method == "PUT"
    assert request.url.path == "/stores/acme-store/call-outcomes/call-1"
    assert request.headers["Idempotency-Key"] == "crm:call-1"
    assert json.loads(request.content) == {
        "customer_phone": PHONE,
        "intent": "order_status",
        "resolution_status": "resolved",
        "summary": "Asked where the order is.",
    }


def test_tp17_permanent_write_rejections_return_false(crm):
    provider, data = commerce()
    assert not run(provider.record_call_outcome(TENANT, STORE, record(crm, customer_phone="+19999999999")))
    assert not run(provider.record_call_outcome(TENANT, STORE, record(crm, summary="x" * 4001)))
    assert data.list_call_outcomes(STORE, PHONE) == []
    assert not run(FakeCrmServer((400, {})).provider().record_call_outcome(TENANT, STORE, record(crm)))


@pytest.mark.parametrize(
    "reply",
    [
        (408, {}),
        (429, {}),
        (500, {}),
        (503, {}),
        (204, {}),
        (307, {}),
        httpx.ConnectError,
        httpx.ReadTimeout,
        httpx.WriteTimeout,
    ],
)
def test_tp18_transient_or_unexpected_write_reply_is_unavailable(crm, reply):
    with pytest.raises(crm.CrmUnavailableError):
        run(FakeCrmServer(reply).provider().record_call_outcome(TENANT, STORE, record(crm)))


@pytest.mark.parametrize(
    "read,write,options",
    [(3.0, 5.0, {}), (1.5, 2.5, {"read_timeout_seconds": 1.5, "write_timeout_seconds": 2.5})],
)
def test_tp19_http_requests_have_read_and_write_deadlines(crm, read, write, options):
    server = FakeCrmServer((200, CUSTOMER), (200, {"call_outcomes": []}), (200, {}))
    provider = server.provider(**options)
    run(provider.find_contact(TENANT, STORE, PHONE))
    run(provider.record_call_outcome(TENANT, STORE, record(crm)))
    assert [request.extensions["timeout"]["read"] for request in server.requests] == [read, read, write]
    assert [request.url.params.get("phone") for request in server.requests[:2]] == [PHONE, PHONE]
    assert server.requests[1].url.path == "/stores/acme-store/call-outcomes"


def test_tp20_provider_logs_never_include_contact_pii(crm, caplog):
    caplog.set_level("DEBUG")
    scenarios = [
        (True, [(200, CUSTOMER), (200, {"call_outcomes": []})]),
        (False, [(200, {})]),
        (True, [(503, {})]),
        (True, [httpx.ConnectError]),
        (False, [(503, {})]),
        (False, [(422, {})]),
    ]
    for read, replies in scenarios:
        provider = FakeCrmServer(*replies).provider()
        try:
            run(
                provider.find_contact(TENANT, STORE, PHONE)
                if read
                else provider.record_call_outcome(TENANT, STORE, record(crm))
            )
        except crm.CrmUnavailableError:
            pass
    logs = [entry for entry in caplog.records if entry.name.startswith("shared.crm")]
    assert logs
    for entry in logs:
        assert all(
            value not in str(entry.__dict__) for value in ("5550000001", "alice@example.com", "Alice Johnson")
        )
        if entry.levelname == "WARNING":
            assert entry.tenant_id == str(TENANT)


@pytest.mark.parametrize("field", ["phone", "store_id", "call_id"])
@pytest.mark.parametrize("blank", ["", "   "])
def test_tp21_blank_inputs_short_circuit_before_io_or_outage(crm, field, blank):
    server = FakeCrmServer()
    fake = memory(crm)
    fake.unavailable = True
    store = blank if field == "store_id" else STORE
    phone = blank if field == "phone" else PHONE
    outcome = record(crm, customer_phone=phone, call_id=blank if field == "call_id" else "call-1")
    for provider in (server.provider(), fake):
        if field != "call_id":
            assert run(provider.find_contact(TENANT, store, phone)) is None
        assert run(provider.record_call_outcome(TENANT, store, outcome)) is False
    assert server.requests == []


def test_tp22_http_path_segments_cannot_change_endpoint(crm):
    server = FakeCrmServer((200, {}), (404, {}))
    provider = server.provider()
    assert run(provider.record_call_outcome(TENANT, STORE, record(crm, call_id="../admin")))
    assert run(provider.find_contact(TENANT, "../x", PHONE)) is None
    assert server.requests[0].url.raw_path == b"/stores/acme-store/call-outcomes/..%2Fadmin"
    assert server.requests[1].url.raw_path.startswith(b"/stores/..%2Fx/customers")


@pytest.mark.parametrize("tier", [{}, {"loyalty_tier": ""}, {"loyalty_tier": None}])
def test_tp23_optional_contact_fields_map_to_absence(crm, tier):
    server = FakeCrmServer(
        (200, {"customer_id": "CUST-1", "name": 5, "email": None, **tier}), (200, {"call_outcomes": []})
    )
    assert run(server.provider().find_contact(TENANT, STORE, PHONE)) == crm.CrmContact(
        "CUST-1", None, None, (), None
    )


def test_tp24_provider_spans_have_tenant_context_without_contact_pii(crm, monkeypatch):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    import shared.crm.mock_http_provider as module

    exporter = InMemorySpanExporter()
    tracing = TracerProvider()
    tracing.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(module, "tracer", tracing.get_tracer(__name__))
    server = FakeCrmServer((200, CUSTOMER), (200, {"call_outcomes": []}), (200, {}))
    provider = server.provider()
    run(provider.find_contact(TENANT, STORE, PHONE))
    run(provider.record_call_outcome(TENANT, STORE, record(crm)))
    spans = exporter.get_finished_spans()
    assert [span.name for span in spans] == ["crm.find_contact", "crm.record_call_outcome"]
    for span in spans:
        assert span.attributes["tenant_id"] == str(TENANT)
        assert span.attributes["crm.store_id"] == STORE
        assert all(
            value not in str(span.attributes)
            for value in ("5550000001", "alice@example.com", "Alice Johnson")
        )
    assert spans[1].attributes["call.id"] == "call-1"
    tracing.shutdown()


def test_tp25_outcomes_stay_with_their_contact(crm):
    for provider in (memory(crm), commerce()[0]):
        if hasattr(provider, "add_contact"):
            provider.add_contact(STORE, "+15550000002", replace(contact(crm), external_id="CUST-2"))
        assert run(provider.record_call_outcome(TENANT, STORE, record(crm)))
        assert run(
            provider.record_call_outcome(
                TENANT,
                STORE,
                record(crm, call_id="other", customer_phone="+15550000002", resolution_status="unresolved"),
            )
        )
        assert run(provider.find_contact(TENANT, STORE, PHONE)).last_outcome == "resolved"
        assert run(provider.find_contact(TENANT, STORE, "+15550000002")).last_outcome == "unresolved"


def test_tp26_same_call_id_is_independent_between_stores(crm):
    for provider in (memory(crm), commerce()[0]):
        if hasattr(provider, "add_contact"):
            provider.add_contact(
                "globex-store", "+15550200001", replace(contact(crm), external_id="GX-CUST-1")
            )
        assert run(provider.record_call_outcome(TENANT, STORE, record(crm)))
        assert run(
            provider.record_call_outcome(
                TENANT,
                "globex-store",
                record(crm, customer_phone="+15550200001", resolution_status="unresolved"),
            )
        )
        assert run(provider.find_contact(TENANT, STORE, PHONE)).last_outcome == "resolved"
        assert run(provider.find_contact(TENANT, "globex-store", "+15550200001")).last_outcome == "unresolved"


def test_tp27_outcomes_not_found_is_unavailable(crm):
    with pytest.raises(crm.CrmUnavailableError):
        run(FakeCrmServer((200, CUSTOMER), (404, {})).provider().find_contact(TENANT, STORE, PHONE))


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(200, text="<html>"),
        (200, []),
        (200, {"call_outcomes": [None]}),
        (200, {"call_outcomes": [{"resolution_status": 5}]}),
    ],
)
def test_tp28_malformed_outcomes_raise_typed_error(crm, reply):
    with pytest.raises(crm.CrmUnavailableError):
        run(FakeCrmServer((200, CUSTOMER), reply).provider().find_contact(TENANT, STORE, PHONE))


@pytest.mark.parametrize("status", [204, 307])
@pytest.mark.parametrize("second_read", [False, True])
def test_tp29_unexpected_read_status_does_not_follow_redirect(crm, status, second_read):
    replies = [(200, CUSTOMER)] if second_read else []
    server = FakeCrmServer(*replies, (status, {}))
    with pytest.raises(crm.CrmUnavailableError):
        run(server.provider().find_contact(TENANT, STORE, PHONE))
    assert len(server.requests) == 1 + second_read
