"""Tests for the pure parts of webhook tenant resolution (no database needed)."""

from uuid import UUID

from services.api_service.webhooks.normalizer import read_call_info, read_tenant_line
from services.api_service.webhooks.tenant_resolver import (
    SOURCE_PHONE_NUMBER,
    SOURCE_PHONE_NUMBER_ID,
    inbound_lookup_keys,
    metadata_match_is_trusted,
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
    message = {"type": "status-update", "call": {"id": "sim-2", "type": "outboundPhoneCall",
                                                 "metadata": {"call_id": "abc"}}}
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
