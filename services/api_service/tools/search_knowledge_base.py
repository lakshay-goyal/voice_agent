"""
Tool: search the tenant's help articles so the agent can answer questions (RAG).

Search order:
  1. vector search - the question is embedded and compared with the article
     chunks in pgvector (cosine distance), only chunks of THIS tenant;
  2. Postgres full text search - when the tenant has no chunks yet or no chunk
     is close enough to the question;
  3. a simple ILIKE search as the last fallback.
"""

from services.api_service.knowledge import repository as knowledge_repository
from services.api_service.knowledge.metrics import KNOWLEDGE_SEARCHES_TOTAL
from services.api_service.tools.base_tool import Tool, ToolContext, require_argument
from shared.embeddings import EmbeddingProvider, create_embedding_provider, to_pgvector_literal
from shared.telemetry import get_tracer

MAX_RESULTS = 3
MAX_CONTENT_LENGTH = 800  # keep answers short: the LLM reads them out loud
MAX_QUERY_LENGTH = 500
# Cosine distance 0 = same meaning, 1 = unrelated. With the sentence-transformer model
# (all-MiniLM-L6-v2) a real answer is usually below 0.6 and unrelated texts sit around
# 0.8-0.95, so above 0.7 we prefer the full text fallback instead of a weak guess.
MAX_USEFUL_DISTANCE = 0.7

tracer = get_tracer(__name__)


class SearchKnowledgeBaseTool(Tool):
    """Find relevant tenant help articles for the agent's answer."""

    name = "search_knowledge_base"

    def __init__(self) -> None:
        # Created on first use, because the provider needs the settings from the context.
        self._embedding_provider: EmbeddingProvider | None = None

    def _get_embedding_provider(self, context: ToolContext) -> EmbeddingProvider:
        if self._embedding_provider is None:
            self._embedding_provider = create_embedding_provider(context.settings)
        return self._embedding_provider

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        query = str(require_argument(arguments, "query")).strip()[:MAX_QUERY_LENGTH]

        with tracer.start_as_current_span("knowledge search") as span:
            span.set_attribute("tenant.id", str(context.tenant_id))
            method, articles = await self._search(context, query)
            span.set_attribute("knowledge.method", method)
            span.set_attribute("knowledge.result_count", len(articles))

        KNOWLEDGE_SEARCHES_TOTAL.labels(method=method).inc()
        if not articles:
            return {"found": 0, "articles": [], "message": "No help article matches this question."}
        return {"found": len(articles), "articles": articles, "search_method": method}

    async def _search(self, context: ToolContext, query: str) -> tuple[str, list[dict]]:
        # The question MUST be embedded by the same provider/model as the chunks.
        embedding_provider = self._get_embedding_provider(context)
        vectors = await embedding_provider.embed([query])
        rows = await knowledge_repository.search_chunks_by_embedding(
            context.database,
            context.tenant_id,
            to_pgvector_literal(vectors[0]),
            MAX_RESULTS,
            embedding_model=embedding_provider.model_name,
        )
        useful_rows = [
            row for row in rows if row["distance"] is not None and row["distance"] < MAX_USEFUL_DISTANCE
        ]
        if useful_rows:
            articles = []
            for row in useful_rows:
                articles.append(
                    {
                        "title": row["title"],
                        "content": row["content"][:MAX_CONTENT_LENGTH],
                        "score": round(1.0 - float(row["distance"]), 3),
                    }
                )
            return "vector", articles

        rows = await knowledge_repository.full_text_search(
            context.database, context.tenant_id, query, MAX_RESULTS
        )
        method = "full_text"
        if not rows:
            rows = await knowledge_repository.simple_text_search(
                context.database, context.tenant_id, query, MAX_RESULTS
            )
            method = "simple_text"
        if not rows:
            return "none", []

        articles = []
        for row in rows:
            articles.append({"title": row["title"], "content": row["content"][:MAX_CONTENT_LENGTH]})
        return method, articles
