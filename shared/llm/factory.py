"""Select the post-call LLM adapter once, keeping vendor details out of callers."""

from shared.config import Settings
from shared.llm.anthropic_client import AnthropicLlmClient
from shared.llm.base import LlmClient
from shared.llm.fake_client import FakeLlmClient

SUPPORTED_LLM_PROVIDERS = ("fake", "anthropic")


def create_llm_client(settings: Settings) -> LlmClient:
    provider = settings.llm_provider.strip().lower()
    if provider == "fake":
        return FakeLlmClient()
    if provider == "anthropic":
        return AnthropicLlmClient(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    raise ValueError("LLM_PROVIDER must be fake or anthropic")
