"""Expose embedding contracts, provider selection, live embedding, and pgvector formatting."""

from shared.embeddings.base import EmbeddingProvider, EmbeddingProviderError
from shared.embeddings.factory import create_embedding_provider
from shared.embeddings.live_query import LiveEmbedding, embed_live_text
from shared.embeddings.vector_format import to_pgvector_literal

__all__ = [
    "EmbeddingProvider",
    "EmbeddingProviderError",
    "LiveEmbedding",
    "create_embedding_provider",
    "embed_live_text",
    "to_pgvector_literal",
]
