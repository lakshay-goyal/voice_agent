"""
Places REAL phone calls through Vapi (https://vapi.ai).

Docs: POST https://api.vapi.ai/call with a Bearer API key,
      GET  https://api.vapi.ai/call?limit=...  lists recent calls.
      GET  https://api.vapi.ai/call/{id} reads current status.

Vapi has no "idempotency key" header for calls, so we put our key into the
assistant's metadata and, when we are unsure whether a dial worked, search the
recent calls for it. (Vapi's Call object has no metadata field, its assistant has.)
"""

from datetime import datetime, timedelta, timezone

import asyncio

import httpx

from services.call_dispatcher.voice_providers.base import (
    OutboundCallRequest,
    ProviderCall,
    VoiceProvider,
    ProviderCallStatus,
    VoiceProviderUnavailableError,
    provider_call_status_from_body,
)

STATUS_TIMEOUT_SECONDS = 5
REQUEST_TIMEOUT_SECONDS = 10
RECENT_CALLS_TO_SEARCH = 100
SEARCH_WINDOW_HOURS = 6  # reconciliation runs within minutes, so a few hours is plenty


def read_our_metadata(call: dict) -> dict:
    """Our metadata on a listed call: normally on its assistant, wherever Vapi returns it."""
    for owner in (call.get("assistant"), call.get("assistantOverrides"), call):
        metadata = owner.get("metadata") if isinstance(owner, dict) else None
        if isinstance(metadata, dict) and metadata.get("dial_idempotency_key"):
            return metadata
    return {}


class VapiVoiceProvider(VoiceProvider):
    """Start and look up real calls through the Vapi HTTP API."""

    name = "vapi"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        default_phone_number_id: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.transport = transport
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.default_phone_number_id = default_phone_number_id

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    async def start_outbound_call(self, request: OutboundCallRequest) -> str:
        # Vapi sends the assistant's metadata back in webhooks -> the API can find our call.
        # The request itself has no metadata field (CreateCallDTO in Vapi's API schema).
        assistant_metadata = {**(request.assistant.get("metadata") or {}), **request.metadata()}
        body = {
            # The tenant's own number; the global setting is only a fallback.
            "phoneNumberId": request.phone_number_id or self.default_phone_number_id,
            "customer": {"number": request.customer_phone, "name": request.customer_name},
            "assistant": {**request.assistant, "metadata": assistant_metadata},
        }
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, transport=self.transport) as client:
            response = await client.post(f"{self.base_url}/call", json=body, headers=self.headers())
            response.raise_for_status()
            return response.json()["id"]

    async def find_call_by_idempotency_key(self, dial_idempotency_key: str) -> ProviderCall | None:
        created_after = datetime.now(timezone.utc) - timedelta(hours=SEARCH_WINDOW_HOURS)
        params = {"limit": RECENT_CALLS_TO_SEARCH, "createdAtGt": created_after.isoformat()}
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, transport=self.transport) as client:
            response = await client.get(f"{self.base_url}/call", params=params, headers=self.headers())
            response.raise_for_status()
            calls = response.json()

        for call in calls:
            metadata = read_our_metadata(call)
            if metadata.get("dial_idempotency_key") == dial_idempotency_key:
                return ProviderCall(
                    provider_call_id=call["id"], status=call.get("status", "unknown"), metadata=metadata
                )
        return None

    async def get_call_status(self, provider_call_id: str) -> ProviderCallStatus | None:
        """Read a call with a total deadline, mapping unusable answers to unavailable."""
        try:
            async with asyncio.timeout(STATUS_TIMEOUT_SECONDS):
                async with httpx.AsyncClient(
                    timeout=STATUS_TIMEOUT_SECONDS, transport=self.transport
                ) as client:
                    response = await client.get(
                        f"{self.base_url}/call/{provider_call_id}", headers=self.headers()
                    )
                    if response.status_code == 404:
                        return None
                    if response.status_code != 200:
                        raise VoiceProviderUnavailableError("Provider status request failed")
                    return provider_call_status_from_body(response.json())
        except (TimeoutError, httpx.HTTPError, ValueError) as error:
            raise VoiceProviderUnavailableError("Provider status request unavailable") from error
