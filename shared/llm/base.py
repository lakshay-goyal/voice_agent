"""One JSON completion seam keeps post-call analysis independent of the LLM vendor."""

from abc import ABC, abstractmethod


class LlmUnavailableError(RuntimeError):
    """The provider could not complete a request; callers may use local rules."""


class LlmResponseError(RuntimeError):
    """A successful HTTP response did not contain a usable structured reply."""


class LlmClient(ABC):
    """The fake and vendor adapters share request and reply validation rules."""

    @abstractmethod
    async def complete_json(self, system: str, user: str, schema: dict, max_tokens: int) -> dict:
        """Return an object conforming to the supported schema subset."""
