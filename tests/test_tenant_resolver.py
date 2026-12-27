"""Webhook tenant resolution and outbound correlation, with a fake repository (no database needed)."""

import asyncio
from uuid import UUID, uuid4

import pytest

from services.api_service.webhooks import repository
from services.api_service.webhooks.call_resolver import get_or_create_call

from services.api_service.webhooks.normalizer import read_call_info, read_tenant_line
from services.api_service.webhooks.tenant_resolver import (
    SOURCE_PHONE_NUMBER,
    SOURCE_PHONE_NUMBER_ID,
    inbound_lookup_keys,
    metadata_match_is_trusted,
    resolve_tenant,
    to_uuid,
)


def _inbound_message(**call_fields) -> dict:
    call = {"id": "sim-1", "type": "inboundPhoneCall", "customer": {"number": "+15551112222"}}
    call.update(call_fields)
    return {"type": "assistant-request", "call": call}


def test_tenant_line_from_call_phone_number_object():
    message = _inbound_message(phoneNumber={"id": "sim-phone-acme", "number": "+15550000001"})
    assert read_tenant_line(message) == ("+15550000001", "sim-phone-acme")


def test_tenant_line_from_phone_number_id_only():
    message = _inbound_message(phoneNumberId="sim-phone-globex")
    assert read_tenant_line(message) == (None, "sim-phone-globex")


def test_tenant_line_from_top_level_phone_number():
    message = _inbound_message()
    message["phoneNumber"] = {"id": "pn-9", "number": "+15550000002"}
    assert read_tenant_line(message) == ("+15550000002", "pn-9")


def test_no_tenant_line():
    assert read_tenant_line(_inbound_message()) == (None, None)


def test_metadata_tenant_id_is_never_read():
    """A caller-controlled metadata.tenant_id must not influence anything we read."""
    message = _inbound_message(metadata={"tenant_id": "00000000-0000-0000-0000-000000000002"})
    call_info = read_call_info(message)
    assert not hasattr(call_info, "tenant_id")
    assert inbound_lookup_keys(call_info) == []


def test_lookup_order_number_first_then_id():
    message = _inbound_message(phoneNumber={"id": "sim-phone-acme", "number": "+15550000001"})
    call_info = read_call_info(message)
    assert inbound_lookup_keys(call_info) == [
        (SOURCE_PHONE_NUMBER, "+15550000001"),
        (SOURCE_PHONE_NUMBER_ID, "sim-phone-acme"),
    ]


def test_call_info_reads_direction_and_metadata_call_id():
    message = {
        "type": "status-update",
        "call": {"id": "sim-2", "type": "outboundPhoneCall", "metadata": {"call_id": "abc"}},
    }
    call_info = read_call_info(message)
    assert call_info.direction == "outbound"
    assert call_info.our_call_id == "abc"


def test_to_uuid_rejects_garbage():
    assert to_uuid("not-a-uuid") is None
    assert to_uuid(None) is None
    assert to_uuid("00000000-0000-0000-0000-000000000001") == UUID("00000000-0000-0000-0000-000000000001")


def test_metadata_match_only_for_unlinked_or_same_call():
    assert metadata_match_is_trusted(None, "sim-1") is True
    assert metadata_match_is_trusted("sim-1", "sim-1") is True
    assert metadata_match_is_trusted("sim-OTHER", "sim-1") is False


# ----- outbound webhooks: Vapi returns our metadata on the assistant, not on the call -----


def outbound_message(**fields) -> dict:
    call = {"id": "vapi-1", "type": "outboundPhoneCall", "phoneNumberId": "line-1", **fields.pop("call", {})}
    return {"type": "status-update", "status": "ringing", "call": call, **fields}


@pytest.mark.parametrize(
    "fields",
    [
        {"call": {"assistant": {"metadata": {"call_id": "abc"}}}},
        {"call": {"assistantOverrides": {"metadata": {"call_id": "abc"}}}},
        {"assistant": {"metadata": {"call_id": "abc"}}},
        {"call": {"metadata": {"call_id": "abc"}}, "assistant": {"metadata": {"call_id": "abc"}}},
    ],
)
def test_our_call_id_is_read_wherever_vapi_puts_metadata(fields):
    assert read_call_info(outbound_message(**fields)).our_call_id == "abc"


def test_contradicting_call_ids_are_not_trusted():
    message = outbound_message(
        call={"metadata": {"call_id": "abc"}}, assistant={"metadata": {"call_id": "another-call"}}
    )
    assert read_call_info(message).our_call_id is None


@pytest.mark.parametrize("junk", ["text", [], {"metadata": "text"}, {"metadata": {"call_id": ""}}])
def test_malformed_assistant_has_no_call_id(junk):
    assert read_call_info(outbound_message(assistant=junk)).our_call_id is None


class FakeCallTable:
    """The calls rows and one tenant line, behind the repository functions the resolver uses."""

    def __init__(self, monkeypatch, calls: list[dict], line_tenant_id: UUID):
        self.calls = calls
        self.line_tenant_id = line_tenant_id
        for name in (
            "find_call_by_provider_id",
            "find_call_by_id",
            "find_tenant_by_provider_phone_id",
            "set_provider_call_id",
        ):
            monkeypatch.setattr(repository, name, getattr(self, name))

    async def find_call_by_provider_id(self, connection, provider_call_id):
        return next((call for call in self.calls if call["provider_call_id"] == provider_call_id), None)

    async def find_call_by_id(self, connection, call_id):
        return next((call for call in self.calls if call["id"] == call_id), None)

    async def find_tenant_by_provider_phone_id(self, connection, provider_phone_number_id):
        return self.line_tenant_id

    async def set_provider_call_id(self, connection, tenant_id, call_id, provider_call_id):
        call = await self.find_call_by_id(connection, call_id)
        call["provider_call_id"] = provider_call_id
        return call


def test_webhook_before_the_dial_answer_links_the_dispatchers_row(monkeypatch):
    """Vapi may send "ringing" before the dispatcher stored the provider id: no second row may appear."""
    tenant_id = uuid4()
    dialed_call = {"id": uuid4(), "tenant_id": tenant_id, "provider_call_id": None}
    FakeCallTable(monkeypatch, [dialed_call], line_tenant_id=tenant_id)
    call_info = read_call_info(
        outbound_message(call={"assistant": {"metadata": {"call_id": str(dialed_call["id"])}}})
    )

    async def handle():
        resolution = await resolve_tenant(None, call_info)
        return resolution, await get_or_create_call(None, resolution, call_info, "api")

    resolution, call = asyncio.run(handle())
    assert (resolution.tenant_id, resolution.source) == (tenant_id, "metadata_call_id")
    assert call["id"] == dialed_call["id"]
    assert dialed_call["provider_call_id"] == "vapi-1"


def test_assistant_metadata_cannot_claim_another_tenants_call(monkeypatch):
    victim_call = {"id": uuid4(), "tenant_id": uuid4(), "provider_call_id": "vapi-victim"}
    own_tenant_id = uuid4()
    FakeCallTable(monkeypatch, [victim_call], line_tenant_id=own_tenant_id)
    call_info = read_call_info(outbound_message(assistant={"metadata": {"call_id": str(victim_call["id"])}}))

    resolution = asyncio.run(resolve_tenant(None, call_info))

    assert resolution.tenant_id == own_tenant_id
    assert resolution.existing_call is None
    assert victim_call["provider_call_id"] == "vapi-victim"
