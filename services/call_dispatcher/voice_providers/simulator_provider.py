"""
Talks to our own fake Vapi (services/voice_simulator).

Lets us test the whole system for free, without real phone calls.
The simulator dedupes on `metadata.dial_idempotency_key`: the same key twice
returns the SAME call, never a second one.

No "scenario" is sent: the simulator picks its script from the call reason,
which build_assistant() writes into the assistant's system prompt.
"""

import httpx

from services.call_dispatcher.voice_providers.base import OutboundCallRequest, ProviderCall, VoiceProvider

REQUEST_TIMEOUT_SECONDS = 10


class SimulatorVoiceProvider(VoiceProvider):
    """Start and look up fake calls through the local voice simulator."""

    name = "simulator"

    def __init__(self, simulator_url: str):
        self.simulator_url = simulator_url.rstrip("/")

    async def start_outbound_call(self, request: OutboundCallRequest) -> str:
        body = {
            "call_id": request.call_id,
            "customer_phone": request.customer_phone,
            "customer_name": request.customer_name,
            "assistant": request.assistant,
            "metadata": request.metadata(),
            "phone_number_id": request.phone_number_id,
        }
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(f"{self.simulator_url}/calls", json=body)
            response.raise_for_status()  # 4xx / 5xx -> exception -> dispatcher handles it
            return response.json()["id"]

    async def find_call_by_idempotency_key(self, dial_idempotency_key: str) -> ProviderCall | None:
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.get(
                f"{self.simulator_url}/calls", params={"dial_idempotency_key": dial_idempotency_key}
            )
            response.raise_for_status()
            calls = response.json().get("calls") or []

        for call in calls:
            metadata = call.get("metadata") or {}
            if metadata.get("dial_idempotency_key") == dial_idempotency_key:
                return ProviderCall(
                    provider_call_id=call["id"], status=call.get("status", "unknown"), metadata=metadata
                )
        return None
