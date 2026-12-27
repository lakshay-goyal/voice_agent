"""
CallSession = everything the simulator remembers about ONE fake call.

Scenarios write into it (messages, transcript lines) and the webhook client
reads from it (call id, customer, metadata) to build Vapi-shaped webhooks.
"""

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

INBOUND_CALL_TYPE = "inboundPhoneCall"
OUTBOUND_CALL_TYPE = "outboundPhoneCall"


def new_provider_call_id() -> str:
    """Vapi gives every call its own id; ours start with "sim-" so they are easy to spot."""
    return f"sim-{uuid.uuid4()}"


@dataclass
class CallSession:
    """Keep the state, conversation, and simulated timing of one fake phone call."""

    provider_call_id: str
    call_type: str  # INBOUND_CALL_TYPE or OUTBOUND_CALL_TYPE
    customer_phone: str
    customer_name: str | None = None
    metadata: dict = field(default_factory=dict)
    assistant: dict = field(default_factory=dict)
    scenario_name: str = "happy"

    # The tenant line used: dialled number (inbound) / caller id (outbound).
    # The api maps it to the tenant via tenant_phone_numbers.
    phone_number_id: str | None = None
    tenant_phone_number: str | None = None

    # Provider-side status, like Vapi reports it (queued, ringing, in-progress, forwarding, ended).
    status: str = "queued"

    # Filled while the call is "played"
    messages: list[dict] = field(default_factory=list)
    transcript_lines: list[str] = field(default_factory=list)
    real_start_monotonic: float = field(default_factory=time.monotonic)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    scripted_seconds: float = 0.0  # pretend talk time added by the scenario

    # ----- helpers used by the webhook client -----

    @property
    def direction(self) -> str:
        return "inbound" if self.call_type == INBOUND_CALL_TYPE else "outbound"

    @property
    def dial_idempotency_key(self) -> str | None:
        """Outbound calls: the dispatcher's key, so one dial never becomes two calls."""
        value = self.metadata.get("dial_idempotency_key")
        return str(value) if value else None

    def to_vapi_call(self) -> dict:
        """The `message.call` object, exactly as docs/CONTRACTS.md describes it."""
        customer = {"number": self.customer_phone}
        if self.customer_name:
            customer["name"] = self.customer_name
        vapi_call = {
            "id": self.provider_call_id,
            "type": self.call_type,
            "customer": customer,
        }
        # Real Vapi has no call.metadata: outbound metadata comes back on the assistant. For an
        # inbound call the provider knows nothing of ours (our order_id is only for the script).
        if self.call_type == OUTBOUND_CALL_TYPE:
            vapi_call["assistant"] = {"metadata": dict(self.metadata)}
        if self.phone_number_id or self.tenant_phone_number:
            phone_number = {"id": self.phone_number_id}
            if self.tenant_phone_number:
                phone_number["number"] = self.tenant_phone_number
            vapi_call["phoneNumber"] = phone_number
            vapi_call["phoneNumberId"] = self.phone_number_id
        return vapi_call

    # ----- helpers used by scenarios -----

    @property
    def first_message(self) -> str:
        return self.assistant.get("firstMessage") or "Hello! How can I help you today?"

    @property
    def call_reason(self) -> str | None:
        """
        Outbound calls do not send the reason directly, but build_assistant()
        writes "Reason for this call: ..." into the system prompt, so we read it there.
        """
        model = self.assistant.get("model") or {}
        for prompt_message in model.get("messages") or []:
            for line in str(prompt_message.get("content", "")).splitlines():
                if line.startswith("Reason for this call:"):
                    return line.split(":", 1)[1].strip() or None
        return None

    def add_talk_time(self, seconds: float) -> None:
        """Move the simulated clock forward (a real call is much slower than our demo)."""
        self.scripted_seconds += seconds

    def simulated_now(self) -> datetime:
        return self.started_at + timedelta(seconds=self.duration_seconds())

    def duration_seconds(self) -> float:
        real_elapsed = time.monotonic() - self.real_start_monotonic
        return round(real_elapsed + self.scripted_seconds, 2)

    def add_message(self, role: str, text: str) -> None:
        """Record one spoken line (role: "assistant", "user" or "tool")."""
        spoken_at_ms = int(self.simulated_now().timestamp() * 1000)
        self.messages.append({"role": role, "message": text, "time": spoken_at_ms})
        if role == "assistant":
            self.transcript_lines.append(f"AI: {text}")
        elif role == "user":
            self.transcript_lines.append(f"User: {text}")

    def assistant_says(self, text: str, talk_seconds: float = 4) -> None:
        self.add_talk_time(talk_seconds)
        self.add_message("assistant", text)

    def user_says(self, text: str, talk_seconds: float = 3) -> None:
        self.add_talk_time(talk_seconds)
        self.add_message("user", text)

    @property
    def transcript(self) -> str:
        return "\n".join(self.transcript_lines)
