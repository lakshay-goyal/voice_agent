"""Prove provider status contracts using local transports; no Docker needed."""

import asyncio
import os
import httpx
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.call_dispatcher.voice_providers import base

from services.call_dispatcher.voice_providers.simulator_provider import SimulatorVoiceProvider
from tests.test_voice_simulator_routes import simulator_app


def test_t10_tp07_simulator_lookup():
    async def scenario():
        app, session = simulator_app()
        session.status = "ended"
        provider = SimulatorVoiceProvider("http://sim", transport=httpx.ASGITransport(app))
        assert await provider.get_call_status("sim-1") == base.ProviderCallStatus(
            "sim-1", "ended", None, session.started_at, None
        )
        assert await provider.get_call_status("unknown") is None

    asyncio.run(scenario())


def test_t10_tp08_simulator_errors():
    async def scenario():
        for kind in [503, 401, "timeout", "json", [], {"id": "a", "status": 7}]:

            def handler(request):
                assert request.url.path == "/calls/id" and request.extensions["timeout"]["read"] == 5
                if kind == "timeout":
                    raise httpx.ConnectTimeout("timeout")
                if kind == "json":
                    return httpx.Response(200, text="not json")
                if isinstance(kind, int):
                    return httpx.Response(kind)
                return httpx.Response(200, json=kind)

            provider = SimulatorVoiceProvider("http://sim", transport=httpx.MockTransport(handler))
            with pytest.raises(base.VoiceProviderUnavailableError):
                await provider.get_call_status("id")

    asyncio.run(scenario())


def test_t10_tp37_simulator_total_deadline():
    async def scenario():
        async def handler(request):
            await asyncio.sleep(6)
            return httpx.Response(200, json={"id": "id"})

        provider = SimulatorVoiceProvider("http://sim", transport=httpx.MockTransport(handler))
        started = asyncio.get_running_loop().time()
        with pytest.raises(base.VoiceProviderUnavailableError):
            await provider.get_call_status("id")
        assert 4.5 <= asyncio.get_running_loop().time() - started < 5.8

    asyncio.run(scenario())
