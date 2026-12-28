"""Select the context agent from CONTEXT_AGENT_PROVIDER at composition time."""

from shared.config import Settings
from shared.context_agent.base import ContextAgent
from shared.context_agent.disabled_agent import DisabledContextAgent
from shared.context_agent.eve_agent import EveContextAgent
from shared.context_agent.fake_agent import FakeContextAgent

SUPPORTED_CONTEXT_AGENT_PROVIDERS = ("disabled", "eve", "fake")


def create_context_agent(settings: Settings) -> ContextAgent:
    """Build the configured agent; reject typos before any question is asked."""
    provider_name = settings.context_agent_provider.strip().lower()
    if provider_name == "disabled":
        return DisabledContextAgent()
    if provider_name == "eve":
        return EveContextAgent(settings)
    if provider_name == "fake":
        return FakeContextAgent()
    raise ValueError(
        f"Unknown CONTEXT_AGENT_PROVIDER '{settings.context_agent_provider}', "
        f"expected one of {SUPPORTED_CONTEXT_AGENT_PROVIDERS}"
    )
