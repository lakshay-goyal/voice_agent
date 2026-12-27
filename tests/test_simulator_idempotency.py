"""Tests for the voice simulator's dial idempotency and inbound tenant line (no api needed)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api_service.webhooks.normalizer import read_call_info
from services.voice_simulator import routes
from services.voice_simulator.call_registry import CallRegistry
from services.voice_simulator.call_session import OUTBOUND_CALL_TYPE, CallSession
from services.voice_simulator.phone_lines import number_for_phone_number_id, phone_number_id_for
from services.voice_simulator.scenarios.factory import SCENARIO_NAMES, choose_scenario_name, create_scenario


@pytest.fixture
def client_and_started(monkeypatch):
    """A simulator app whose calls are recorded instead of played (no webhooks are sent)."""
    started_calls = []

    def fake_start(call_session, webhook_client, requested_scenario, is_inbound=False):
        started_calls.append(call_session)

    monkeypatch.setattr(routes, "start_call_in_background", fake_start)
    app = FastAPI()
    app.include_router(routes.router)
    app.state.call_registry = CallRegistry()
    app.state.webhook_client = None
    return TestClient(app), started_calls


def test_same_dial_key_returns_the_same_call(client_and_started):
    client, started_calls = client_and_started
    body = {
        "customer_phone": "+15551234567",
        "metadata": {"call_id": "c-1", "dial_idempotency_key": "dial-1"},
        "phone_number_id": "sim-phone-acme",
    }

    first = client.post("/calls", json=body).json()
    second = client.post("/calls", json=body).json()

    assert first["id"] == second["id"]
    assert len(started_calls) == 1  # no second phone call
    assert started_calls[0].to_vapi_call()["phoneNumberId"] == "sim-phone-acme"
    assert started_calls[0].to_vapi_call()["phoneNumber"] == {
        "id": "sim-phone-acme",
        "number": "+15550000001",
    }


def test_outbound_webhooks_carry_metadata_on_the_assistant_like_real_vapi(client_and_started):
    client, started_calls = client_and_started
    metadata = {"call_id": "c-1", "dial_idempotency_key": "dial-1"}
    client.post("/calls", json={"customer_phone": "+15551234567", "metadata": metadata})

    vapi_call = started_calls[0].to_vapi_call()
    assert "metadata" not in vapi_call
    assert vapi_call["assistant"]["metadata"] == metadata
    # The api must still find its call from this shape.
    assert read_call_info({"call": vapi_call}).our_call_id == "c-1"


def test_different_dial_keys_make_different_calls(client_and_started):
    client, started_calls = client_and_started
    first = client.post(
        "/calls", json={"customer_phone": "+1555", "metadata": {"dial_idempotency_key": "a"}}
    ).json()
    second = client.post(
        "/calls", json={"customer_phone": "+1555", "metadata": {"dial_idempotency_key": "b"}}
    ).json()
    assert first["id"] != second["id"]
    assert len(started_calls) == 2


def test_lookup_by_dial_key(client_and_started):
    client, _ = client_and_started
    created = client.post(
        "/calls", json={"customer_phone": "+1555", "metadata": {"dial_idempotency_key": "k"}}
    ).json()

    found = client.get("/calls", params={"dial_idempotency_key": "k"}).json()
    assert found["calls"][0]["id"] == created["id"]
    assert found["calls"][0]["metadata"]["dial_idempotency_key"] == "k"
    assert client.get("/calls", params={"dial_idempotency_key": "missing"}).json() == {"calls": []}


def test_inbound_sends_the_dialled_tenant_line(client_and_started):
    client, started_calls = client_and_started
    client.post(
        "/simulate/inbound", json={"customer_phone": "+15551112222", "to_phone_number": "+15550000002"}
    )
    vapi_call = started_calls[0].to_vapi_call()
    assert vapi_call["phoneNumber"] == {"id": "sim-phone-globex", "number": "+15550000002"}
    assert vapi_call["phoneNumberId"] == "sim-phone-globex"
    # Real Vapi has no call.metadata, and it knows nothing of ours about an inbound call.
    assert "metadata" not in vapi_call and "assistant" not in vapi_call


def test_inbound_defaults_to_the_acme_line(client_and_started):
    client, started_calls = client_and_started
    client.post("/simulate/inbound", json={"customer_phone": "+15551112222"})
    assert started_calls[0].to_vapi_call()["phoneNumber"]["number"] == "+15550000001"


def test_registry_without_key_never_dedupes():
    registry = CallRegistry()
    session = CallSession(provider_call_id="sim-1", call_type=OUTBOUND_CALL_TYPE, customer_phone="+1")
    registry.register(session)
    assert registry.find_by_dial_key(None) is None
    assert registry.get("sim-1") is session


def test_phone_lines():
    assert phone_number_id_for("+15550000001") == "sim-phone-acme"
    assert phone_number_id_for("+1 999") == "sim-phone-1999"
    assert number_for_phone_number_id("sim-phone-globex") == "+15550000002"
    assert number_for_phone_number_id(None) is None


def test_new_scenarios_are_registered():
    assert "transfer" in SCENARIO_NAMES and "order_status" in SCENARIO_NAMES
    assert create_scenario("transfer").name == "transfer"
    assert create_scenario("order_status").name == "order_status"
    assert choose_scenario_name("transfer", None) == "transfer"
    assert choose_scenario_name(None, "Customer wants a human") == "transfer"
    assert choose_scenario_name(None, "Your order is delayed") == "order_status"
    assert choose_scenario_name(None, "Customer complaint, open a ticket") == "needs_ticket"
