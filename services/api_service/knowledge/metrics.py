"""Prometheus metrics for the knowledge base / RAG (shown on the API's /metrics page)."""

from prometheus_client import Counter

KNOWLEDGE_SEARCHES_TOTAL = Counter(
    "knowledge_searches_total",
    "Knowledge base searches by the method that produced the answer",
    ["method"],  # vector | full_text | simple_text | none
)

KNOWLEDGE_CHUNKS_INDEXED_TOTAL = Counter(
    "knowledge_chunks_indexed_total",
    "Article chunks embedded and stored in pgvector",
)

KNOWLEDGE_UPLOADS_TOTAL = Counter(
    "knowledge_uploads_total",
    "Knowledge documents uploaded through the API",
    ["outcome"],  # stored | rejected
)
