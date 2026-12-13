"""Prove provider status contracts using local transports; no Docker needed."""

import asyncio
import os
from datetime import datetime, timezone
import httpx
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.call_dispatcher.voice_providers import base

from services.call_dispatcher.voice_providers.vapi_provider import VapiVoiceProvider


def test_t10_tp09_vapi_status_and_auth():
    def handler(request):
        assert request.method == "GET" and request.url.path == "/call/abc-1"
        assert request.headers["Authorization"] == "Bearer key-1"
        assert request.extensions["timeout"]["read"] == 5
        return httpx.Response(
            200,
            json=dict(
                id="abc-1",
                status="ended",
                endedReason="customer-ended-call",
                startedAt="2026-11-30T10:00:00.000Z",
                endedAt="2026-11-30T10:01:35.000Z",
            ),
        )

    provider = VapiVoiceProvider("http://vapi", "key-1", "phone", transport=httpx.MockTransport(handler))
    status = asyncio.run(provider.get_call_status("abc-1"))
    assert status == base.ProviderCallStatus(
        "abc-1",
        "ended",
        "customer-ended-call",
        datetime(2026, 11, 30, 10, tzinfo=timezone.utc),
        datetime(2026, 11, 30, 10, 1, 35, tzinfo=timezone.utc),
    )


def test_t10_tp10_vapi_errors_and_deadline():
    async def scenario():
        for kind in [404, 400, 500, "timeout", [], {"id": "a", "status": 7}, "slow"]:

            async def handler(request):
                if kind == "timeout":
                    raise httpx.ReadTimeout("timeout")
                if kind == "slow":
                    await asyncio.sleep(6)
                    return httpx.Response(200, json={"id": "a"})
                return httpx.Response(kind) if isinstance(kind, int) else httpx.Response(200, json=kind)

            provider = VapiVoiceProvider(
                "http://vapi", "key", "phone", transport=httpx.MockTransport(handler)
            )
            if kind == 404:
                assert await provider.get_call_status("a") is None
            else:
                started = asyncio.get_running_loop().time()
                with pytest.raises(base.VoiceProviderUnavailableError):
                    await provider.get_call_status("a")
                if kind == "slow":
                    assert 4.5 <= asyncio.get_running_loop().time() - started < 5.8

    asyncio.run(scenario())
