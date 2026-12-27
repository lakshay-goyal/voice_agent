"""
Embed one short text while somebody is waiting for the answer.

Why this is separate from normal embedding: background indexing should be patient
(several attempts, long time-outs), but a caller on the phone hears silence. A live
tool has 8 seconds in total, so a live embedding gets one attempt and about 2 seconds.
When that fails we return None, and the caller of this function uses a search that
needs no vector. A slow embedding service must never make a live question fail.

The post-call worker uses it too: it has its own time limit per event, and a memory
without a vector is still useful.
"""

import asyncio
from dataclasses import dataclass

from shared.config import Settings
from shared.embeddings.base import EmbeddingProvider, EmbeddingProviderError
from shared.embeddings.factory import create_embedding_provider
from shared.embeddings.vector_format import to_pgvector_literal
from shared.telemetry import get_logger

logger = get_logger(__name__)

LIVE_EMBEDDING_TIMEOUT_SECONDS = 2.0


@dataclass(frozen=True)
class LiveEmbedding:
    """A vector ready for SQL, with the model name so only comparable vectors are compared."""

    vector_literal: str
    model_name: str


async def embed_live_text(
    settings: Settings, text: str, embedding_provider: EmbeddingProvider | None = None
) -> LiveEmbedding | None:
    """Return the vector, or None when it is not available within the live deadline."""
    try:
        # Creating the provider can fail too (missing API key), so it happens inside the try.
        provider = embedding_provider or create_embedding_provider(settings, max_attempts=1)
        # The deadline covers the whole call, whatever provider (and retries) are behind it.
        async with asyncio.timeout(LIVE_EMBEDDING_TIMEOUT_SECONDS):
            vectors = await provider.embed([text])
    except (EmbeddingProviderError, TimeoutError) as error:
        logger.warning(
            "Live embedding unavailable, continuing without a vector",
            extra={"error_type": type(error).__name__},
        )
        return None
    return LiveEmbedding(to_pgvector_literal(vectors[0]), provider.model_name)
