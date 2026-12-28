"""The simulated refund question uses get_company_context and speaks its result. No Docker needed."""

import asyncio
import json
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest

from services.voice_simulator.call_session import OUTBOUND_CALL_TYPE, CallSession
from services.voice_simulator.scenarios.factory import (
    choose_scenario_name,
    create_scenario,
    scenario_for_reason,
)
from services.voice_simulator.scenarios.policy_question import (
    NO_ANSWER_SENTENCE,
    PolicyQuestionScenario,
    describe_company_context,
)
from services.voice_simulator.webhook_client import VapiWebhookClient

AGENT_ANSWER = {"source": "context_agent", "answered": True, "answer": "Yes, until Friday."}
LOCAL_EVIDENCE = {
    "source": "local_evidence",
    "answered": False,
    "evidence": {
        "policies": [{"title": "Refunds", "content": "Within\n30 days."}],
        "orders": [{"order_id": "ORD-1001", "status": "delivered"}],
    },
}


@pytest.mark.parametrize(
    ("result", "sentence"),
    [
        (AGENT_ANSWER, "Yes, until Friday."),
        (
            LOCAL_EVIDENCE,
            "According to our policy 'Refunds': Within 30 days. Your latest order ORD-1001 is delivered.",
        ),
        ({"answered": False, "evidence": {"policies": [], "orders": []}}, NO_ANSWER_SENTENCE),
        ({"error": "not_authorized"}, NO_ANSWER_SENTENCE),
        (None, NO_ANSWER_SENTENCE),
    ],
)
def test_result_becomes_a_spoken_sentence(result, sentence):
    assert describe_company_context(result) == sentence


def test_reason_with_policy_selects_the_scenario_but_older_words_win():
    assert scenario_for_reason("Question about the refund policy") == "policy_question"
    assert scenario_for_reason("Order ORD-1001 and the return Policy") == "order_status"
    assert scenario_for_reason("Policy complaint") == "needs_ticket"
    assert scenario_for_reason("Policy reminder, no-answer") == "no_answer"
    assert isinstance(create_scenario("policy_question"), PolicyQuestionScenario)
    assert choose_scenario_name("policy_question", "Shipping delay") == "policy_question"


def test_call_asks_the_context_tool_once_and_reports_the_spoken_answer(monkeypatch):
    messages = []

    async def receive(request):
        message = json.loads(request.content)["message"]
        messages.append(message)
        if message["type"] != "tool-calls":
            return httpx.Response(200, json={})
        tool_call_id = message["toolCallList"][0]["id"]
        results = [{"toolCallId": tool_call_id, "result": json.dumps(AGENT_ANSWER)}]
        return httpx.Response(200, json={"results": results})

    async def no_pause(self):
        pass

    monkeypatch.setattr(PolicyQuestionScenario, "pause", no_pause)
    session = CallSession("sim-policy", OUTBOUND_CALL_TYPE, "+15550000001", metadata={"order_id": "ORD-1002"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(receive), timeout=1) as client:
            await PolicyQuestionScenario().play(session, VapiWebhookClient("http://api", "secret", client))

    asyncio.run(run())
    assert [message["type"] for message in messages] == [
        "status-update",
        "status-update",
        "tool-calls",
        "status-update",
        "end-of-call-report",
    ]
    function = messages[2]["toolCallList"][0]["function"]
    assert function["name"] == "get_company_context"
    assert "refund policy" in function["arguments"]["question"]
    assert "ORD-1002" in function["arguments"]["question"]
    assert "Yes, until Friday." in session.transcript
