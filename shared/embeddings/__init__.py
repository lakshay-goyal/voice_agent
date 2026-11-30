"""Expose embedding contracts, provider selection, and pgvector formatting."""

from shared.embeddings.base import EmbeddingProvider
from shared.embeddings.factory import create_embedding_provider
from shared.embeddings.vector_format import to_pgvector_literal

__all__ = ["EmbeddingProvider", "create_embedding_provider", "to_pgvector_literal"]
