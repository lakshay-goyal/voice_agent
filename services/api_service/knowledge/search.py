"""
KnowledgeSearcher - find the tenant's articles that answer a question (RAG).

Shared by every tool that searches articles, so they all rank and fall back alike.

Search order:
  1. vector search - the question is embedded and compared with the article
     chunks in pgvector (cosine distance), only chunks of THIS tenant;
  2. Postgres full text search - when the embedding service does not answer in
     time, the tenant has no chunks yet, or no chunk is close enough;
  3. a simple ILIKE search as the last fallback.
"""

from uuid import UUID

from services.api_service.knowledge import repository
from services.api_service.knowledge.metrics import KNOWLEDGE_SEARCHES_TOTAL
from shared.config import Settings
from shared.database.connection import Database
from shared.embeddings import EmbeddingProvider, embed_live_text
from shared.telemetry import get_tracer

MAX_CONTENT_LENGTH = 800  # keep answers short: the LLM reads them out loud
MAX_QUERY_LENGTH = 500
# Cosine distance 0 = same meaning, 1 = unrelated. With the sentence-transformer model
# (all-MiniLM-L6-v2) a real answer is usually below 0.6 and unrelated texts sit around
# 0.8-0.95, so above 0.7 we prefer the full text fallback instead of a weak guess.
MAX_USEFUL_DISTANCE = 0.7

tracer = get_tracer(__name__)


class KnowledgeSearcher:
    """Searches one tenant's articles, optionally only one category ('help' | 'policy')."""

    def __init__(self, settings: Settings, embedding_provider: EmbeddingProvider | None = None):
        self.settings = settings
        self.embedding_provider = embedding_provider  # None = the configured one

    async def search(
        self, database: Database, tenant_id: UUID, query: str, limit: int, category: str | None = None
    ) -> tuple[str, list[dict]]:
        """Return (method, articles); method is vector | full_text | simple_text | none."""
        question = query.strip()[:MAX_QUERY_LENGTH]
        if not question:
            return "none", []  # an empty ILIKE pattern would match every article
        with tracer.start_as_current_span("knowledge search") as span:
            span.set_attribute("tenant.id", str(tenant_id))
            method, articles = await self._search(database, tenant_id, question, limit, category)
            span.set_attribute("knowledge.method", method)
            span.set_attribute("knowledge.result_count", len(articles))
        KNOWLEDGE_SEARCHES_TOTAL.labels(method=method).inc()
        return method, articles

    async def _search(
        self, database: Database, tenant_id: UUID, question: str, limit: int, category: str | None
    ) -> tuple[str, list[dict]]:
        articles = await self._search_by_meaning(database, tenant_id, question, limit, category)
        if articles:
            return "vector", articles

        rows = await repository.full_text_search(database, tenant_id, question, limit, category)
        if not rows and articles is None:
            # Embedding outage: accept a looser match. While embeddings work, "nothing close"
            # means the articles do not answer the question, so a loose match would mislead.
            rows = await repository.full_text_search_any_word(database, tenant_id, question, limit, category)
        if rows:
            return "full_text", [to_article(row) for row in rows]

        rows = await repository.simple_text_search(database, tenant_id, question, limit, category)
        if rows:
            return "simple_text", [to_article(row) for row in rows]
        return "none", []

    async def _search_by_meaning(
        self, database: Database, tenant_id: UUID, question: str, limit: int, category: str | None
    ) -> list[dict] | None:
        """None when there is no vector (embedding outage), empty when nothing is close enough."""
        # The question MUST be embedded by the same provider/model as the chunks.
        embedding = await embed_live_text(self.settings, question, self.embedding_provider)
        if embedding is None:
            return None
        rows = await repository.search_chunks_by_embedding(
            database,
            tenant_id,
            embedding.vector_literal,
            limit,
            embedding_model=embedding.model_name,
            category=category,
        )
        articles = []
        for row in rows:
            # An all-zero vector (a question of only stop words) has no usable distance.
            if row["distance"] is not None and row["distance"] < MAX_USEFUL_DISTANCE:
                articles.append({**to_article(row), "score": round(1.0 - float(row["distance"]), 3)})
        return articles


def to_article(row) -> dict:
    return {"title": row["title"], "content": row["content"][:MAX_CONTENT_LENGTH]}
