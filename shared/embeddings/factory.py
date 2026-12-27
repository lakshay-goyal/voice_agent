"""
FACTORY for embedding providers.

    EMBEDDING_PROVIDER=openai  -> OpenAIEmbeddingProvider: any OpenAI-compatible API.
                                  docker-compose points it at our local embedding-service
                                  (a real sentence-transformer model); production can point
                                  it at https://api.openai.com/v1 (see openai_provider.py).
    EMBEDDING_PROVIDER=hashing -> HashingEmbeddingProvider: pure Python word hashing,
                                  no network (unit tests, offline laptops).

Both return EMBEDDING_DIMENSIONS numbers (384 = knowledge_chunks.embedding vector(384)).
"""

from shared.config import Settings
from shared.embeddings.base import EmbeddingProvider
from shared.embeddings.hashing_provider import HashingEmbeddingProvider
from shared.embeddings.openai_provider import DEFAULT_MAX_ATTEMPTS, OpenAIEmbeddingProvider


def create_embedding_provider(
    settings: Settings, max_attempts: int = DEFAULT_MAX_ATTEMPTS
) -> EmbeddingProvider:
    """`max_attempts` is lowered to 1 for live questions (see live_query.py); indexing keeps the default."""
    provider_name = settings.embedding_provider.lower()

    if provider_name == "hashing":
        return HashingEmbeddingProvider(dimensions=settings.embedding_dimensions)

    if provider_name == "openai":
        return OpenAIEmbeddingProvider(
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            model=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
            max_attempts=max_attempts,
        )

    raise ValueError(
        f"Unknown EMBEDDING_PROVIDER '{settings.embedding_provider}' (use 'hashing' or 'openai')"
    )
