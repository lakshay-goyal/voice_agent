"""
Places REAL phone calls through Vapi (https://vapi.ai).

Docs: POST https://api.vapi.ai/call with a Bearer API key,
      GET  https://api.vapi.ai/call?limit=...  lists recent calls.

Vapi has no "idempotency key" header for calls, so we put our key into the
call's metadata and, when we are unsure whether a dial worked, search the
recent calls for it.
"""

from datetime import datetime, timedelta, timezone

import httpx

from services.call_dispatcher.voice_providers.base import OutboundCallRequest, ProviderCall, VoiceProvider

REQUEST_TIMEOUT_SECONDS = 10
RECENT_CALLS_TO_SEARCH = 100
SEARCH_WINDOW_HOURS = 6  # reconciliation runs within minutes, so a few hours is plenty


class VapiVoiceProvider(VoiceProvider):
    """Start and look up real calls through the Vapi HTTP API."""

    name = "vapi"

    def __init__(self, base_url: str, api_key: str, default_phone_number_id: str):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.default_phone_number_id = default_phone_number_id

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    async def start_outbound_call(self, request: OutboundCallRequest) -> str:
        body = {
            # The tenant's own number; the global setting is only a fallback.
            "phoneNumberId": request.phone_number_id or self.default_phone_number_id,
            "customer": {"number": request.customer_phone, "name": request.customer_name},
            "assistant": request.assistant,
            # Vapi sends this back in every webhook -> the API can find our call.
            "metadata": request.metadata(),
        }
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(f"{self.base_url}/call", json=body, headers=self.headers())
            response.raise_for_status()
            return response.json()["id"]

    async def find_call_by_idempotency_key(self, dial_idempotency_key: str) -> ProviderCall | None:
        created_after = datetime.now(timezone.utc) - timedelta(hours=SEARCH_WINDOW_HOURS)
        params = {"limit": RECENT_CALLS_TO_SEARCH, "createdAtGt": created_after.isoformat()}
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.get(f"{self.base_url}/call", params=params, headers=self.headers())
            response.raise_for_status()
            calls = response.json()

        for call in calls:
            metadata = call.get("metadata") or {}
            if metadata.get("dial_idempotency_key") == dial_idempotency_key:
                return ProviderCall(
                    provider_call_id=call["id"], status=call.get("status", "unknown"), metadata=metadata
                )
        return None
