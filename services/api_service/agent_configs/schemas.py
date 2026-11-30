"""Request / response shapes for agent configurations."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from shared.voice.assistant_builder import ALL_TOOL_NAMES


class AgentConfigCreate(BaseModel):
    """Validate the prompt, voice, and tools supplied when creating an agent setup."""

    name: str = Field(min_length=1)
    system_prompt: str = Field(min_length=1)
    first_message: str = Field(min_length=1)
    voice_id: str = "jennifer"
    llm_model: str = "gpt-4o-mini"
    enabled_tools: list[str] = Field(default_factory=lambda: list(ALL_TOOL_NAMES))
    is_default: bool = Field(default=False, description="true = activate it right away (tenant default)")


class AgentConfigUpdate(BaseModel):
    """Every field is optional: only the fields you send are changed. A change creates a new version."""

    name: str | None = Field(default=None, min_length=1)
    system_prompt: str | None = Field(default=None, min_length=1)
    first_message: str | None = Field(default=None, min_length=1)
    voice_id: str | None = None
    llm_model: str | None = None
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
    enabled_tools: list[str]
    changed_fields: list[str]
    created_at: datetime
