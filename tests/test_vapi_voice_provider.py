"""Prove provider status contracts using local transports; no Docker needed."""

import asyncio
import json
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


# Every property of CreateCallDTO in Vapi's OpenAPI schema (checked December 2026).
CREATE_CALL_FIELDS = {
    "assistant",
    "assistantId",
    "assistantOverrides",
    "assistantVersion",
    "customer",
    "customerId",
    "customers",
    "name",
    "phoneNumber",
    "phoneNumberId",
    "schedulePlan",
    "squad",
    "squadId",
    "squadOverrides",
    "squadVersion",
    "transport",
    "workflow",
    "workflowId",
    "workflowOverrides",
}


def outbound_request() -> base.OutboundCallRequest:
    return base.OutboundCallRequest(
        call_id="our-call-1",
        dial_idempotency_key="job-1:1",
        customer_phone="+15551234567",
        customer_name="Alice",
        assistant={"name": "Support", "metadata": {"theme": "blue"}},
        phone_number_id="line-1",
        extra_metadata={"order_id": "ORD-1001"},
    )


def test_outbound_call_carries_our_metadata_on_the_assistant():
    """Vapi's Call object has no metadata field; the assistant's metadata does come back in webhooks."""
    sent_bodies = []

    def handler(request):
        sent_bodies.append(json.loads(request.content))
        return httpx.Response(201, json={"id": "vapi-1"})

    provider = VapiVoiceProvider("http://vapi", "key", "phone", transport=httpx.MockTransport(handler))
    request = outbound_request()

    assert asyncio.run(provider.start_outbound_call(request)) == "vapi-1"
    assert sent_bodies[0]["assistant"] == {
        "name": "Support",
        "metadata": {
            "theme": "blue",
            "call_id": "our-call-1",
            "dial_idempotency_key": "job-1:1",
            "order_id": "ORD-1001",
        },
    }
    assert request.assistant["metadata"] == {"theme": "blue"}  # the caller's dict is not changed
    assert set(sent_bodies[0]) <= CREATE_CALL_FIELDS  # an unknown field could make Vapi refuse the dial


@pytest.mark.parametrize(
    "where",
    [
        {"assistant": {"metadata": {"dial_idempotency_key": "job-1:1"}}},
        {"assistantOverrides": {"metadata": {"dial_idempotency_key": "job-1:1"}}},
        {"metadata": {"dial_idempotency_key": "job-1:1"}},
    ],
)
def test_unsure_dial_is_found_by_its_key_wherever_vapi_keeps_it(where):
    def handler(request):
        other_call = {"id": "other", "assistant": {"metadata": {"dial_idempotency_key": "job-2:1"}}}
        return httpx.Response(
            200, json=[{"id": "bare"}, other_call, {"id": "ours", "status": "queued", **where}]
        )

    provider = VapiVoiceProvider("http://vapi", "key", "phone", transport=httpx.MockTransport(handler))

    found = asyncio.run(provider.find_call_by_idempotency_key("job-1:1"))
    assert (found.provider_call_id, found.status) == ("ours", "queued")
    assert asyncio.run(provider.find_call_by_idempotency_key("job-9:1")) is None
