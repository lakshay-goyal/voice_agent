"""
SQL for customer_memories.

Shared because two services write memories (post-call: call summaries, API: notes) and
the live tools read them. Every query is scoped by tenant AND customer (or by the
tenant's own source key), so one customer's memories never reach another caller.

`source_key` is UNIQUE per tenant ('call:<call id>' | 'note:<uuid>'): saving the same
source twice keeps one row, which makes replays harmless.
"""

from datetime import datetime
from uuid import UUID

import asyncpg

KIND_CALL_SUMMARY = "call_summary"
KIND_NOTE = "note"

MEMORY_COLUMNS = "id, customer_id, kind, content, occurred_at, created_at"


def call_source_key(call_id: UUID | str) -> str:
    """One memory per call: the key makes a second save of the same call impossible."""
    return f"call:{call_id}"


async def insert_memory(
    connection_or_database,
    tenant_id: UUID | str,
    customer_id: UUID | str,
    kind: str,
    content: str,
    source_key: str,
    embedding_literal: str | None,
    embedding_model: str | None,
    occurred_at: datetime | None = None,
) -> asyncpg.Record | None:
    """Save one memory (occurred_at None = now). Returns None when this source was already saved."""
    return await connection_or_database.fetchrow(
        f"""
        INSERT INTO customer_memories (tenant_id, customer_id, kind, content, source_key,
                                       embedding, embedding_model, occurred_at)
        VALUES ($1, $2, $3, $4, $5, $6::vector, $7, COALESCE($8, now()))
        ON CONFLICT (tenant_id, source_key) DO NOTHING
        RETURNING {MEMORY_COLUMNS}
        """,
        tenant_id,
        customer_id,
        kind,
        content,
        source_key,
        embedding_literal,
        embedding_model,
        occurred_at,
    )


async def upsert_memory_without_vector(
    connection: asyncpg.Connection,
    tenant_id: UUID | str,
    customer_id: UUID | str,
    kind: str,
    content: str,
    source_key: str,
    occurred_at: datetime | None,
) -> None:
    """
    Save corrected text for a source, or create the memory when there was none.

    The old vector describes the old text, so it is dropped: a wrong vector would
    rank the memory for the wrong questions. Recall still finds the row by date.
    """
    await connection.execute(
        """
        INSERT INTO customer_memories (tenant_id, customer_id, kind, content, source_key, occurred_at)
        VALUES ($1, $2, $3, $4, $5, COALESCE($6, now()))
        ON CONFLICT (tenant_id, source_key) DO UPDATE
        SET content = EXCLUDED.content, embedding = NULL, embedding_model = NULL
        WHERE customer_memories.content IS DISTINCT FROM EXCLUDED.content
        """,
        tenant_id,
        customer_id,
        kind,
        content,
        source_key,
        occurred_at,
    )


async def list_recent_memories(
    database, tenant_id: UUID | str, customer_id: UUID | str, limit: int
) -> list[asyncpg.Record]:
    """Newest first."""
    return await database.fetch(
        f"""
        SELECT {MEMORY_COLUMNS}
        FROM customer_memories
        WHERE tenant_id = $1 AND customer_id = $2
        ORDER BY occurred_at DESC, id
        LIMIT $3
        """,
        tenant_id,
        customer_id,
        limit,
    )


async def list_recent_memories_without_vector(
    database, tenant_id: UUID | str, customer_id: UUID | str, embedding_model: str, limit: int
) -> list[asyncpg.Record]:
    """Memories the vector search cannot see: no vector, or one made by another model."""
    return await database.fetch(
        f"""
        SELECT {MEMORY_COLUMNS}
        FROM customer_memories
        WHERE tenant_id = $1 AND customer_id = $2
          AND (embedding IS NULL OR embedding_model IS DISTINCT FROM $3)
        ORDER BY occurred_at DESC, id
        LIMIT $4
        """,
        tenant_id,
        customer_id,
        embedding_model,
        limit,
    )


async def search_memories_by_embedding(
    database,
    tenant_id: UUID | str,
    customer_id: UUID | str,
    embedding_literal: str,
    embedding_model: str,
    limit: int,
) -> list[asyncpg.Record]:
    """Closest memories first. Vectors of different models cannot be compared, so the model must match."""
    return await database.fetch(
        f"""
        SELECT {MEMORY_COLUMNS}
        FROM customer_memories
        WHERE tenant_id = $1 AND customer_id = $2
          AND embedding IS NOT NULL AND embedding_model = $4
        ORDER BY embedding <=> $3::vector, occurred_at DESC
        LIMIT $5
        """,
        tenant_id,
        customer_id,
        embedding_literal,
        embedding_model,
        limit,
    )


async def delete_memory(database, tenant_id: UUID, customer_id: UUID, memory_id: UUID) -> bool:
    """False when this customer of this tenant has no such memory."""
    deleted_id = await database.fetchval(
        """
        DELETE FROM customer_memories
        WHERE tenant_id = $1 AND customer_id = $2 AND id = $3
        RETURNING id
        """,
        tenant_id,
        customer_id,
        memory_id,
    )
    return deleted_id is not None
