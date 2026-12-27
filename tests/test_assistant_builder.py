"""Prove spec 08 provider behavior; no Docker needed except repository tests."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest
from shared.security.redaction import redact_secrets
from shared.voice.assistant_builder import build_assistant
from services.api_service.agent_configs.fallback import FALLBACK_AGENT_CONFIG


def assistant(**values):
    return build_assistant({**FALLBACK_AGENT_CONFIG, **values}, "http://api/webhooks/vapi", "secret")


def test_tp01_selected_providers_reach_vapi():
    result = assistant(llm_provider="anthropic", voice_provider="11labs")
    assert result["model"]["provider"] == "anthropic"
    assert result["voice"]["provider"] == "11labs"


@pytest.mark.parametrize("value", [None, ""])
def test_tp02_missing_or_empty_providers_use_defaults(value):
    config = {k: v for k, v in FALLBACK_AGENT_CONFIG.items() if k not in ("llm_provider", "voice_provider")}
    for row in [config, {**config, "llm_provider": value, "voice_provider": value}]:
        result = build_assistant(row, "http://api", "secret")
        assert (result["model"]["provider"], result["voice"]["provider"]) == ("openai", "vapi")


def test_tp03_fallback_records_provider_defaults():
    assert FALLBACK_AGENT_CONFIG["llm_provider"] == "openai"
    assert FALLBACK_AGENT_CONFIG["voice_provider"] == "vapi"
    result = assistant()
    assert (result["model"]["provider"], result["voice"]["provider"]) == ("openai", "vapi")


def test_tp04_stored_custom_provider_passes_through():
    assert assistant(llm_provider="custom-x")["model"]["provider"] == "custom-x"


def servers_of(result: dict) -> list[dict]:
    return [result["server"], *(tool["server"] for tool in result["model"]["tools"] if "server" in tool)]


def test_every_webhook_server_sends_the_secret_as_a_header():
    """Vapi removed the inline "secret" field: with it our webhook secret never arrived (401)."""
    servers = servers_of(assistant())
    assert len(servers) > 1
    for server in servers:
        assert server["headers"] == {"X-Vapi-Secret": "secret"}
        assert "secret" not in server


def test_the_secret_header_is_hidden_when_vapi_sends_the_assistant_back():
    """Webhooks contain the assistant, and every webhook body is stored in the inbox."""
    stored = redact_secrets({"message": {"assistant": assistant()}})
    assert [server["headers"] for server in servers_of(stored["message"]["assistant"])] == [
        {"X-Vapi-Secret": "***"}
    ] * len(servers_of(stored["message"]["assistant"]))


def test_only_the_assistant_server_retries():
    """Call reports must not get lost; a live tool call must not be repeated while the caller waits."""
    result = assistant()
    assert result["server"]["backoffPlan"]["maxRetries"] == 3
    assert 401 in result["server"]["backoffPlan"]["excludedStatusCodes"]
    assert all("backoffPlan" not in tool.get("server", {}) for tool in result["model"]["tools"])


def test_agent_that_may_transfer_gets_vapis_transfer_tool_without_a_number():
    """Without a destination Vapi asks our server, which only answers with an approved number."""
    result = assistant(enabled_tools=["get_call_history", "transfer_to_human"])

    transfer_tool = result["model"]["tools"][-1]
    assert transfer_tool["type"] == "transferCall"
    assert "destinations" not in transfer_tool
    assert {message["type"] for message in transfer_tool["messages"]} == {"request-start", "request-failed"}
    assert "transferCall" in result["model"]["messages"][0]["content"]
    assert "transfer-destination-request" in result["serverMessages"]


def test_agent_that_may_not_transfer_gets_no_transfer_tool():
    result = assistant(enabled_tools=["get_call_history"])
    assert [tool["type"] for tool in result["model"]["tools"]] == ["function"]
    assert "transferCall" not in result["model"]["messages"][0]["content"]
