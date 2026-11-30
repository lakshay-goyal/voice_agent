"""
Request / response models of POST /v1/embeddings - the OpenAI wire format.

Because we speak exactly the OpenAI format, the platform's OpenAIEmbeddingProvider
works against this service AND against api.openai.com without code changes.
"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# Limits protect the CPU: one request must not keep the model busy for minutes.
MAX_TEXTS_PER_REQUEST = 256
MAX_CHARACTERS_PER_TEXT = 8_000


class EmbeddingRequest(BaseModel):
    """Body of POST /v1/embeddings (the fields OpenAI documents that we support)."""

    input: str | list[str]
    model: str = Field(min_length=1, max_length=200)
    # "float" = JSON numbers. "base64" = little-endian float32 bytes (the official
    # OpenAI Python SDK asks for base64 by default, so we support both).
    encoding_format: Literal["float", "base64"] = "float"
    dimensions: int | None = Field(default=None, ge=1)
    user: str | None = Field(default=None, max_length=256)

    @field_validator("input")
    @classmethod
    def check_input_size(cls, value: str | list[str]) -> str | list[str]:
        texts = [value] if isinstance(value, str) else value
        if not texts:
            raise ValueError("input must contain at least one text")
        if len(texts) > MAX_TEXTS_PER_REQUEST:
            raise ValueError(f"input may contain at most {MAX_TEXTS_PER_REQUEST} texts")
        for text in texts:
            if not text.strip():
                raise ValueError("input texts must not be empty")
            if len(text) > MAX_CHARACTERS_PER_TEXT:
                raise ValueError(f"every input text must be at most {MAX_CHARACTERS_PER_TEXT} characters")
        return value

    def texts(self) -> list[str]:
        """`input` always as a list."""
        return [self.input] if isinstance(self.input, str) else list(self.input)


class EmbeddingItem(BaseModel):
    """Represent one input's vector and position in an embedding API response."""

    object: Literal["embedding"] = "embedding"
    index: int
    embedding: list[float] | str  # str when encoding_format="base64"


class EmbeddingUsage(BaseModel):
    """Report token counts in the embedding API's response format."""

    prompt_tokens: int
    total_tokens: int


class EmbeddingResponse(BaseModel):
    """Return embedding vectors, model identity, and usage to API clients."""

    object: Literal["list"] = "list"
    data: list[EmbeddingItem]
    model: str
    usage: EmbeddingUsage
