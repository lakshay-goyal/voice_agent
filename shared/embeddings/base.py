"""
The EmbeddingProvider interface.

An "embedding" turns a piece of text into a list of numbers (a vector).
Texts that mean similar things get vectors that point in similar directions,
so we can find the help article closest to a caller's question with a simple
distance calculation in Postgres (pgvector).

Every implementation (local hashing, OpenAI-compatible HTTP API, ...) follows this interface, so
the knowledge base code never cares which one is configured.
"""

from abc import ABC, abstractmethod


class EmbeddingProviderError(RuntimeError):
    """The provider could not give us vectors. Callers catch this to continue without them."""


class EmbeddingProvider(ABC):
    """Turns texts into vectors of a fixed length (`dimensions`)."""

    @property
    @abstractmethod
    def dimensions(self) -> int:
        """Length of every vector. Must match the `vector(N)` column in knowledge_chunks."""

    @property
    def model_name(self) -> str:
        """
        Which model made the vectors. Stored next to every chunk (knowledge_chunks.embedding_model),
        so the API can re-embed old chunks after the model changes: vectors of two
        different models must never be compared with each other.
        """
        return type(self).__name__

    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one vector per text, in the same order as `texts`."""
