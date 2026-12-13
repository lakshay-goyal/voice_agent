"""Request / response shapes for agent configurations."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from shared.voice.assistant_builder import (
    ALL_TOOL_NAMES,
    DEFAULT_LLM_PROVIDER,
    DEFAULT_VOICE_PROVIDER,
    SUPPORTED_LLM_PROVIDERS,
    SUPPORTED_VOICE_PROVIDERS,
)


def validate_llm_provider(value: str | None) -> str | None:
    """Validate exact provider IDs at the API boundary, leaving null updates alone."""
    if value is not None and value not in SUPPORTED_LLM_PROVIDERS:
        raise ValueError("Unsupported llm_provider")
    return value


def validate_voice_provider(value: str | None) -> str | None:
    """Reject unrecognized voice vendors before any configuration writes."""
    if value is not None and value not in SUPPORTED_VOICE_PROVIDERS:
        raise ValueError("Unsupported voice_provider")
    return value


class AgentConfigCreate(BaseModel):
    """Validate the prompt, voice, and tools supplied when creating an agent setup."""

    name: str = Field(min_length=1)
    system_prompt: str = Field(min_length=1)
    first_message: str = Field(min_length=1)
    voice_id: str = "jennifer"
    llm_model: str = "gpt-4o-mini"
    llm_provider: str = DEFAULT_LLM_PROVIDER
    voice_provider: str = DEFAULT_VOICE_PROVIDER
    _validate_llm_provider = field_validator("llm_provider")(validate_llm_provider)
    _validate_voice_provider = field_validator("voice_provider")(validate_voice_provider)
    enabled_tools: list[str] = Field(default_factory=lambda: list(ALL_TOOL_NAMES))
    is_default: bool = Field(default=False, description="true = activate it right away (tenant default)")


class AgentConfigUpdate(BaseModel):
    """Every field is optional: only the fields you send are changed. A change creates a new version."""

    name: str | None = Field(default=None, min_length=1)
    system_prompt: str | None = Field(default=None, min_length=1)
    first_message: str | None = Field(default=None, min_length=1)
    voice_id: str | None = None
    llm_model: str | None = None
    llm_provider: str | None = None
    voice_provider: str | None = None
    _validate_llm_provider = field_validator("llm_provider")(validate_llm_provider)
    _validate_voice_provider = field_validator("voice_provider")(validate_voice_provider)
    enabled_tools: list[str] | None = None
    is_default: bool | None = Field(default=None, description="true = also activate this config")


class AgentConfigOut(BaseModel):
    """Return a saved agent setup and its active version to API clients."""

    id: UUID
    tenant_id: UUID
    name: str
    system_prompt: str
    first_message: str
    voice_id: str
    llm_model: str
    llm_provider: str
    voice_provider: str
    enabled_tools: list[str]
    is_default: bool
    version: int
    created_at: datetime
    updated_at: datetime


class AgentConfigVersionOut(BaseModel):
    """Return one historical agent setup with the fields changed in that version."""

    agent_config_id: UUID
    version: int
    name: str
    system_prompt: str
    first_message: str
    voice_id: str
    llm_model: str
    llm_provider: str | None
    voice_provider: str | None
    enabled_tools: list[str]
    changed_fields: list[str]
    created_at: datetime
