"""Prove spec 08 provider behavior; no Docker needed except repository tests."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncio
import pytest
from services.voice_simulator.scenarios.base import CallScenario, find_first_article
from services.voice_simulator.call_session import CallSession
from services.api_service.webhooks.call_envelope import build_call_report_payload


@pytest.mark.parametrize("articles", [[{"title": "B"}], ["x", {"title": "B"}]])
def test_tp05_returns_first_article_dictionary(articles):
    assert find_first_article({"found": 1, "articles": articles}) == {"title": "B"}


@pytest.mark.parametrize(
    "result",
    [
        [{"title": "A"}],
        {"results": [{"title": "A"}]},
        {"items": [{"title": "A"}]},
        {"matches": [{"title": "A"}]},
        {"title": "A"},
        {"error": "x"},
        {"articles": []},
        {"articles": "x"},
        None,
    ],
)
def test_tp06_rejects_noncontract_shapes(result):
    assert find_first_article(result) is None


class Scenario(CallScenario):
    """Provide the concrete scenario required to exercise shared helpers."""

    async def play(self, call_session, webhook_client):
        pass


class FakeWebhookClient:
    """Return the knowledge tool's supplied response without a network."""

    def __init__(self, result):
        self.result = result

    async def call_tool(self, *args):
        return self.result


@pytest.mark.parametrize(
    "result,expected",
    [
        ({"error": "x"}, "I could not find an article"),
        ({"results": [{"title": "A"}]}, "I could not find an article"),
        ({"articles": [{"title": "A", "content": "c"}]}, "According to our article 'A': c"),
    ],
)
def test_tp22_search_speaks_only_contract_articles(result, expected):
    session = CallSession("sim-test", "inboundPhoneCall", "+15550000000")
    sentence = asyncio.run(Scenario().search_knowledge(session, FakeWebhookClient(result), "returns"))
    assert sentence.startswith(expected)


@pytest.mark.parametrize("articles,expected", [([None, "x", 1], None), ([{}, {"title": "B"}], {})])
def test_tp27_first_dictionary_includes_empty_dictionary(articles, expected):
    assert find_first_article({"articles": articles}) == expected


class RecordingWebhookClient:
    """Keep the webhooks a scenario sends, without a network."""

    def __init__(self):
        self.sent = []

    async def send(self, session, message_type, extra_fields=None):
        self.sent.append({"type": message_type, "call": session.to_vapi_call(), **(extra_fields or {})})


@pytest.mark.parametrize("duration_seconds", [0, 42.4])
def test_final_report_has_no_duration_field_like_real_vapi(duration_seconds):
    client = RecordingWebhookClient()
    session = CallSession("sim-test", "inboundPhoneCall", "+15550000000")
    asyncio.run(
        Scenario().send_end_of_call_report(
            session, client, "customer-ended-call", "Summary", duration_seconds, has_recording=False
        )
    )

    report = client.sent[0]
    assert "durationSeconds" not in report
    assert build_call_report_payload(report)["duration_seconds"] == int(duration_seconds)
