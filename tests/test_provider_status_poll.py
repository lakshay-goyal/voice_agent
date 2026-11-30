"""Prove provider status contracts using local transports; no Docker needed."""

import asyncio
import os
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")
from services.call_dispatcher.voice_providers import base

from prometheus_client import REGISTRY


def metric(result):
    return (
        REGISTRY.get_sample_value(
            "call_dispatcher_provider_status_polls_total", {"provider": "fake", "result": result}
        )
        or 0
    )


def test_t10_tp03_classification():
    from services.call_dispatcher.voice_providers import status_poll as poll

    for status in [
        "scheduled",
        "queued",
        "ringing",
        "in-progress",
        "forwarding",
        "ended",
        "paused",
        "unknown",
    ]:
        expected = (
            "active"
            if status in ["scheduled", "queued", "ringing", "in-progress", "forwarding"]
            else "ended"
            if status == "ended"
            else "unknown"
        )
        assert (
            poll.classify_provider_status(base.ProviderCallStatus("id", status, None, None, None)) == expected
        )
    assert poll.classify_provider_status(None) == "unknown"


def test_t10_tp04_poll_counts_results_and_only_catches_unavailable():
    from services.call_dispatcher.voice_providers import status_poll as poll

    class Provider:
        name = "fake"

        async def get_call_status(self, call_id):
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    async def scenario():
        provider = Provider()
        status = base.ProviderCallStatus("id", "in-progress", None, None, None)
        for answer, kind in [
            (status, "active"),
            (None, "unknown"),
            (base.VoiceProviderUnavailableError(), "unavailable"),
        ]:
            provider.answer = answer
            before = metric(kind)
            result = await poll.poll_call_status(provider, "id")
            assert result.kind == kind and result.status == (status if kind == "active" else None)
            assert metric(kind) == before + 1
        provider.answer = RuntimeError("bug")
        with pytest.raises(RuntimeError):
            await poll.poll_call_status(provider, "id")

    asyncio.run(scenario())
