"""JSON completions: base contract, schema_check, fake_client, anthropic_client, metrics, factory.

Add another vendor beside anthropic_client and select it in factory; callers use only this seam.
"""

from shared.llm.base import LlmClient, LlmResponseError, LlmUnavailableError
from shared.llm.factory import create_llm_client

__all__ = ["LlmClient", "LlmUnavailableError", "LlmResponseError", "create_llm_client"]
