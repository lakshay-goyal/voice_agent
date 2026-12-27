"""
Recall what we know about a customer, for the live tools and the assistant's prompt.

With a question, the memories closest in meaning come first. Some memories have no
usable vector (the embedding service was down when they were saved), and a pure vector
search would hide them for ever, so part of the result is kept for the newest of those.
Without a question, or while the embedding service is down, the newest memories win.
"""

from uuid import UUID

from shared.config import Settings
from shared.customer_memory import memory_repository
from shared.embeddings import embed_live_text

MAX_QUERY_LENGTH = 500


async def recall_memories(
    database, settings: Settings, tenant_id: UUID, customer_id: UUID | None, query: str | None, limit: int
) -> list[dict]:
    """Return [{date, kind, content}]. An unknown caller (customer_id None) has no memories."""
    if customer_id is None or limit <= 0:
        return []

    question = (query or "").strip()[:MAX_QUERY_LENGTH]
    embedding = await embed_live_text(settings, question) if question else None
    if embedding is None:
        rows = await memory_repository.list_recent_memories(database, tenant_id, customer_id, limit)
        return [to_memory(row) for row in rows]

    similar_rows = await memory_repository.search_memories_by_embedding(
        database, tenant_id, customer_id, embedding.vector_literal, embedding.model_name, limit
    )
    rows_without_vector = await memory_repository.list_recent_memories_without_vector(
        database, tenant_id, customer_id, embedding.model_name, limit
    )
    return [to_memory(row) for row in combine_memories(similar_rows, rows_without_vector, limit)]


def combine_memories(similar_rows: list, rows_without_vector: list, limit: int) -> list:
    """At most half of the places go to rows without a vector, unless there are too few similar ones."""
    places_for_similar = max(limit - len(rows_without_vector), limit - limit // 2)
    chosen = similar_rows[:places_for_similar]
    return chosen + rows_without_vector[: limit - len(chosen)]


def to_memory(row) -> dict:
    """JSON-friendly, because tools send it to the voice model as is."""
    return {
        "date": row["occurred_at"].date().isoformat(),
        "kind": row["kind"],
        "content": row["content"],
    }
