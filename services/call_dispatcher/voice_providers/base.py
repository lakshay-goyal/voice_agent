"""
The VoiceProvider interface.

The dispatcher only talks to this small interface, so we can swap the
fake simulator for real Vapi (or another company) without touching the
dispatcher code (Open/Closed + Dependency Inversion from SOLID).

Duplicate-dial protection: every dial carries a `dial_idempotency_key`
("<call job id>:<attempt>"). If we are not sure whether a dial worked (crash,
timeout), `find_call_by_idempotency_key()` asks the provider "did you place a
call with this key?" instead of blindly dialing again.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class OutboundCallRequest:
    """Everything a provider needs to place one outbound call."""

    call_id: str  # OUR calls.id - sent as metadata so webhooks can find the call
    dial_idempotency_key: str  # "<call job id>:<attempt>" - same key = same dial
    customer_phone: str
    customer_name: str
    assistant: dict  # built by shared.voice.assistant_builder.build_assistant
    phone_number_id: str | None  # the TENANT's outbound line at the provider (caller id)
    extra_metadata: dict = field(default_factory=dict)  # e.g. {"order_id": "ORD-1234"}

    def metadata(self) -> dict:
        """The metadata the provider stores with the call and sends back in every webhook."""
        metadata = {"call_id": self.call_id, "dial_idempotency_key": self.dial_idempotency_key}
        metadata.update(self.extra_metadata)
        return metadata


@dataclass
class ProviderCall:
    """A call as the provider knows it (answer to "do you know this key?")."""

    provider_call_id: str
    status: str
    metadata: dict


class VoiceProvider(ABC):
    """Define how dialing and duplicate-call lookup work across voice providers."""

    name: str = "unknown"

    @abstractmethod
    async def get_call_status(self, provider_call_id: str) -> "ProviderCallStatus | None":
        """Poll one call outside a transaction; None means the provider answered 404."""

    @abstractmethod
    async def start_outbound_call(self, request: OutboundCallRequest) -> str:
        """Ask the provider to dial. Returns the provider's own call id."""

    @abstractmethod
    async def find_call_by_idempotency_key(self, dial_idempotency_key: str) -> ProviderCall | None:
        """Return the call the provider placed with this key, or None if it never placed one."""


@dataclass(frozen=True)
class ProviderCallStatus:
    """The provider's view of one call for timeout reconciliation."""

    provider_call_id: str
    status: str
    ended_reason: str | None
    started_at: datetime | None
    ended_at: datetime | None


class VoiceProviderUnavailableError(Exception):
    """The provider could not answer a status request reliably."""


def parse_provider_timestamp(value: object) -> datetime | None:
    """Parse ISO provider times, interpreting naive values as UTC."""
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return timestamp if timestamp.tzinfo is not None else timestamp.replace(tzinfo=timezone.utc)


def provider_call_status_from_body(body: object) -> ProviderCallStatus:
    """Validate the status boundary so malformed success replies become unavailable."""
    if not isinstance(body, dict) or not isinstance(body.get("id"), str):
        raise VoiceProviderUnavailableError("Invalid provider status body")
    status = body.get("status", "unknown")
    if not isinstance(status, str):
        raise VoiceProviderUnavailableError("Invalid provider status")
    reason = body.get("endedReason")
    return ProviderCallStatus(
        body["id"],
        status,
        reason if isinstance(reason, str) else None,
        parse_provider_timestamp(body.get("startedAt")),
        parse_provider_timestamp(body.get("endedAt")),
    )
