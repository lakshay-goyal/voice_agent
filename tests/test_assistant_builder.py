"""Prove spec 08 provider behavior; no Docker needed except repository tests."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest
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
