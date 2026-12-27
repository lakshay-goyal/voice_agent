"""Prove spec 08 provider behavior; no Docker needed except repository tests."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest
from pydantic import ValidationError
from services.api_service.agent_configs.schemas import AgentConfigCreate, AgentConfigUpdate

BASE = {"name": "Support", "system_prompt": "Help", "first_message": "Hello"}
LLMS = ("openai", "anthropic", "google", "groq", "azure-openai")
VOICES = ("vapi", "11labs", "azure", "cartesia", "deepgram", "openai", "playht")


def test_tp07_create_defaults_to_existing_providers():
    body = AgentConfigCreate(**BASE)
    assert body.llm_provider == "openai"
    assert body.voice_provider == "vapi"
    assert body.voice_id == "Elliot"  # one of Vapi's built-in voices; the old "jennifer" is not


@pytest.mark.parametrize("schema", [AgentConfigCreate, AgentConfigUpdate])
@pytest.mark.parametrize(
    "field,value",
    [
        ("llm_provider", "gpt"),
        ("llm_provider", "OpenAI"),
        ("llm_provider", " openai "),
        ("voice_provider", ""),
        ("voice_provider", "Vapi"),
        ("voice_provider", " vapi "),
    ],
)
def test_tp08_invalid_provider_names_name_the_field(schema, field, value):
    with pytest.raises(ValidationError) as error:
        schema(**BASE, **{field: value})
    assert error.value.errors()[0]["loc"] == (field,)


@pytest.mark.parametrize("field,values", [("llm_provider", LLMS), ("voice_provider", VOICES)])
def test_tp08_all_contract_provider_names_are_preserved(field, values):
    for schema in [AgentConfigCreate, AgentConfigUpdate]:
        for value in values:
            assert getattr(schema(**BASE, **{field: value}), field) == value
