"""
Normalizer - reads the parts that EVERY Vapi webhook shares into simple Python values.

Only the files in this folder know Vapi's field names (camelCase, ms timestamps, ...):
  - normalizer.py      : `message.call` (ids, customer, tenant line) + dedupe keys
  - call_envelope.py   : status-update / end-of-call-report -> domain event payloads
  - tool_envelope.py   : tool-calls -> ToolCallRequest objects for the gateway
If the provider changes its format, these are the only files to fix.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from shared.telemetry import get_logger

logger = get_logger(__name__)

INBOUND_CALL_TYPE = "inboundPhoneCall"
ONCE_PER_CALL_TYPES = ("assistant-request", "end-of-call-report")
CALL_TYPE_DIRECTIONS = {
    INBOUND_CALL_TYPE: "inbound",
    "webCall": "inbound",
    "outboundPhoneCall": "outbound",
}


# A NUL character, or half of an emoji: legal in JSON text, but Postgres refuses to store them.
UNSTORABLE_CHARACTERS = re.compile("[\x00\ud800-\udfff]")


@dataclass
class ProviderCallInfo:
    """The `message.call` part of every webhook (plus the tenant line the call used)."""

    provider_call_id: str
    direction: str  # 'inbound' | 'outbound'
    customer_phone: str | None
    customer_name: str | None
    our_call_id: str | None  # our calls.id, sent as metadata by our dispatcher for outbound calls
    tenant_phone_number: str | None  # the tenant line the customer dialled / was called from
    provider_phone_number_id: str | None  # Vapi's id for that line (phoneNumberId)


def remove_unstorable_characters(data: Any) -> Any:
    """
    Clean every key and text of a webhook, also inside nested dicts and lists.
    WHY: one such character makes the INSERT fail, and with it the whole webhook.
    """
    if isinstance(data, str):
        return UNSTORABLE_CHARACTERS.sub("", data)
    if isinstance(data, list):
        return [remove_unstorable_characters(item) for item in data]
    if isinstance(data, dict):
        return {
            remove_unstorable_characters(key): remove_unstorable_characters(value)
            for key, value in data.items()
        }
    return data


def _read_text(value) -> str | None:
    """Turn a value into a non-empty string, or None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def read_tenant_line(message: dict) -> tuple[str | None, str | None]:
    """
    Which of OUR phone lines is this call on? Returns (number, provider_phone_number_id).

    Vapi may send the line in a few places, so we look in each:
      message.call.phoneNumber = {"id", "number"}
      message.call.phoneNumberId
      message.phoneNumber      = {"id", "number"}   (top level, on some message types)
    """
    call = message.get("call") or {}
    number = None
    phone_number_id = None

    for phone_object in (call.get("phoneNumber"), message.get("phoneNumber")):
        if isinstance(phone_object, dict):
            number = number or _read_text(phone_object.get("number"))
            phone_number_id = phone_number_id or _read_text(phone_object.get("id"))

    phone_number_id = (
        phone_number_id or _read_text(call.get("phoneNumberId")) or _read_text(message.get("phoneNumberId"))
    )
    return number, phone_number_id


def read_our_call_id(message: dict) -> str | None:
    """
    The call_id our dispatcher put into the metadata of an outbound call.

    Vapi's call object has no metadata of its own: metadata belongs to the assistant, which
    Vapi sends back inside the call and next to it. If two places disagree we trust neither.
    """
    call = message.get("call") or {}
    found_ids = set()
    for owner in (call, call.get("assistant"), call.get("assistantOverrides"), message.get("assistant")):
        metadata = owner.get("metadata") if isinstance(owner, dict) else None
        call_id = _read_text(metadata.get("call_id")) if isinstance(metadata, dict) else None
        if call_id is not None:
            found_ids.add(call_id)

    if len(found_ids) > 1:
        logger.warning(
            "Webhook metadata names more than one call, ignored",
            extra={"provider_call_id": str(call.get("id") or "")},
        )
        return None
    return found_ids.pop() if found_ids else None


def read_call_info(message: dict) -> ProviderCallInfo:
    call = message.get("call") or {}
    customer = call.get("customer") or {}
    tenant_phone_number, provider_phone_number_id = read_tenant_line(message)
    call_type = call.get("type")
    direction = CALL_TYPE_DIRECTIONS.get(call_type) if isinstance(call_type, str) else None
    if direction is None:
        direction = "inbound"
        logger.warning(
            "Unknown provider call type; defaulting to inbound",
            extra={"call_type": call_type, "provider_call_id": str(call.get("id") or "")},
        )
    return ProviderCallInfo(
        provider_call_id=str(call.get("id") or ""),
        direction=direction,
        customer_phone=_read_text(customer.get("number")),
        customer_name=_read_text(customer.get("name")),
        our_call_id=read_our_call_id(message),
        tenant_phone_number=tenant_phone_number,
        provider_phone_number_id=provider_phone_number_id,
    )


def ms_to_datetime(milliseconds) -> datetime:
    """Vapi sends times as milliseconds since 1970. No value -> now."""
    if milliseconds is None:
        return datetime.now(timezone.utc)
    return datetime.fromtimestamp(float(milliseconds) / 1000, tz=timezone.utc)


def build_dedupe_key(message: dict) -> str:
    """Unique key for a non-tool webhook (see docs/CONTRACTS.md)."""
    call_id = (message.get("call") or {}).get("id")
    message_type = message.get("type")
    status = message.get("status")
    if message_type == "status-update" and isinstance(status, str) and status:
        return f"{call_id}:status-update:{status}"
    if message_type in ONCE_PER_CALL_TYPES:
        return f"{call_id}:{message_type}"

    content = {key: value for key, value in message.items() if key != "timestamp"}
    canonical_message = json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(canonical_message.encode()).hexdigest()[:32]
    return f"{call_id}:{message_type}:sha256:{digest}"


def build_call_event_key(call_id, event_type: str) -> str:
    """
    Inbox key that allows ONE call.started / call.ended per call (see call_envelope.py).

    This domain-event marker stays stable across webhook key format changes, so
    even retries first stored under an older format cannot emit a second event.
    The call-dispatcher's reconcile_calls query builds the same text in SQL
    ('call-event:' || calls.id || ':' || event type) - keep both in sync.
    """
    return f"call-event:{call_id}:{event_type}"
