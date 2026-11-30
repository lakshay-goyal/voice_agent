"""Prove the CRM conversation and provider-shaped webhook sequence; no Docker needed."""

import asyncio
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest

from services.voice_simulator.call_session import OUTBOUND_CALL_TYPE, CallSession
from services.voice_simulator.webhook_client import VapiWebhookClient


@pytest.mark.parametrize(
    ("result", "sentence"),
    [
        (
            {"found": True, "contact": {"name": "Alice", "last_outcome": "resolved"}},
            "Thanks, Alice. I can see your account. Your last call was marked resolved.",
        ),
        ({"found": True, "contact": {"name": "Alice"}}, "Thanks, Alice. I can see your account."),
        ({"found": True, "contact": {"name": None}}, "Thanks, there. I can see your account."),
        ({"found": True, "contact": None}, "Thanks, there. I can see your account."),
        ({"found": False}, "I could not find you in our customer records."),
        (None, "I'm sorry, I could not reach our customer records right now."),
        ({"error": "x"}, "I'm sorry, I could not reach our customer records right now."),
    ],
)
def test_tp04_describes_crm_result(result, sentence):
    from services.voice_simulator.scenarios.crm_lookup import describe_crm_contact

    assert describe_crm_contact(result) == sentence


@pytest.mark.parametrize("tool_result", [{"found": True, "contact": {"name": "Alice"}}, None])
def test_tp05_tp06_crm_play_finishes_with_report(tool_result, monkeypatch):
    from services.voice_simulator.scenarios.crm_lookup import CrmLookupScenario

    messages = []

    async def receive(request):
        import json

        message = json.loads(request.content)["message"]
        messages.append(message)
        if message["type"] == "tool-calls":
            tool_id = message["toolCallList"][0]["id"]
            result = {"result": tool_result} if tool_result else {"error": "CRM unavailable"}
            return httpx.Response(200, json={"results": [{"toolCallId": tool_id, **result}]})
        return httpx.Response(200, json={})

    async def no_pause(self):
        pass

    monkeypatch.setattr(CrmLookupScenario, "pause", no_pause)
    session = CallSession("sim-crm-proof", OUTBOUND_CALL_TYPE, "+15550000001")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(receive), timeout=1) as client:
            webhook = VapiWebhookClient("http://api", "secret", client)
            await CrmLookupScenario().play(session, webhook)

    asyncio.run(run())
    assert [(message["type"], message.get("status")) for message in messages] == [
        ("status-update", "ringing"),
        ("status-update", "in-progress"),
        ("tool-calls", None),
        ("status-update", "ended"),
        ("end-of-call-report", None),
    ]
    tool = messages[2]["toolCallList"][0]["function"]
    assert tool == {"name": "lookup_crm_contact", "arguments": {}}
    report = messages[-1]
    assert session.provider_call_id in report["summary"]
    assert report["endedReason"] == "customer-ended-call"
    assert ("Thanks, Alice." if tool_result else "could not reach") in report["transcript"]
