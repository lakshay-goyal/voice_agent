"""
SQL for knowledge_articles and knowledge_chunks (used by the API and the search tool).

Every query filters by tenant_id: one company must never read another
company's help articles.

Vectors are sent as text ('[0.1,0.2,...]') and cast with `::vector`
(see shared/embeddings/vector_format.py).

`category` ('help' | 'policy') is an optional filter on reads: None means both.
"""

from uuid import UUID

import asyncpg

from shared.database.connection import Database

ARTICLE_COLUMNS = "id, tenant_id, title, content, category, storage_key, created_at"


async def insert_article(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    article_id: UUID,
    title: str,
    content: str,
    storage_key: str | None,
    category: str,
) -> asyncpg.Record:
    return await connection.fetchrow(
        f"""
        INSERT INTO knowledge_articles (id, tenant_id, title, content, storage_key, category)
        VALUES ($1, $2, $3, $4, $5, $6)
        RETURNING {ARTICLE_COLUMNS}
        """,
        article_id,
        tenant_id,
        title,
        content,
        storage_key,
        category,
    )


async def update_article_category(
    database: Database, tenant_id: UUID, article_id: UUID, category: str
) -> asyncpg.Record | None:
    """None when the article does not exist in THIS tenant (the route answers 404)."""
    return await database.fetchrow(
        f"""
        UPDATE knowledge_articles
        SET category = $3
        WHERE tenant_id = $1 AND id = $2
        RETURNING {ARTICLE_COLUMNS}
        """,
        tenant_id,
        article_id,
        category,
    )


async def insert_chunk(
    connection: asyncpg.Connection,
    tenant_id: UUID,
    article_id: UUID,
    chunk_index: int,
    content: str,
    embedding_literal: str,
    embedding_model: str,
) -> None:
    await connection.execute(
        """
        INSERT INTO knowledge_chunks (tenant_id, article_id, chunk_index, content, embedding, embedding_model)
        VALUES ($1, $2, $3, $4, $5::vector, $6)
        ON CONFLICT (article_id, chunk_index) DO NOTHING
        """,
        tenant_id,
        article_id,
        chunk_index,
        content,
        embedding_literal,
        embedding_model,
    )


async def delete_chunks_of_article(connection: asyncpg.Connection, tenant_id: UUID, article_id: UUID) -> None:
    """Remove an article's chunks before re-embedding it (same transaction as the new inserts)."""
    await connection.execute(
        "DELETE FROM knowledge_chunks WHERE tenant_id = $1 AND article_id = $2",
        tenant_id,
        article_id,
    )


async def list_articles(
    database: Database, tenant_id: UUID, limit: int, category: str | None = None
) -> list[asyncpg.Record]:
    return await database.fetch(
        f"""
        SELECT {ARTICLE_COLUMNS}
        FROM knowledge_articles
        WHERE tenant_id = $1 AND ($3::text IS NULL OR category = $3)
        ORDER BY created_at DESC
        LIMIT $2
        """,
        tenant_id,
        limit,
        category,
    )


async def list_articles_needing_embeddings(
    database: Database, tenant_id: UUID | None, embedding_model: str, limit: int
) -> list[asyncpg.Record]:
    """
    Articles whose chunks must be (re)computed:
      - articles with no chunks at all (saved before embeddings existed, or by old code), or
      - articles with a chunk made by ANOTHER embedding model (the model was changed;
        vectors of different models cannot be compared).

    tenant_id=None is only used by the API start-up maintenance step (all tenants):
    each returned row carries its own tenant_id, and its chunks are written with
    exactly that tenant_id.
    """
    return await database.fetch(
        f"""
        SELECT {ARTICLE_COLUMNS}
        FROM knowledge_articles article
        WHERE ($1::uuid IS NULL OR article.tenant_id = $1)
          AND (
                NOT EXISTS (SELECT 1 FROM knowledge_chunks chunk WHERE chunk.article_id = article.id)
             OR EXISTS (
                    SELECT 1 FROM knowledge_chunks chunk
                    WHERE chunk.article_id = article.id
                      AND chunk.embedding_model IS DISTINCT FROM $2
                )
          )
        ORDER BY created_at
        LIMIT $3
        """,
        tenant_id,
        embedding_model,
        limit,
    )


async def search_chunks_by_embedding(
    database: Database,
    tenant_id: UUID,
    query_embedding_literal: str,
    limit: int,
    embedding_model: str,
    category: str | None = None,
) -> list[asyncpg.Record]:
    """
    Nearest chunks by COSINE distance (`<=>`): 0 = same direction, 1 = nothing in common.
    The tenant filter is part of the query, so another tenant's chunks are never compared.
    Only chunks embedded by the SAME model as the question are compared (`embedding_model`).
    """
    async with database.transaction() as connection:
        # pgvector >= 0.8: keep scanning the HNSW index until `limit` rows of THIS tenant
        # are found (otherwise the tenant filter could leave us with fewer rows).
        await connection.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        return await connection.fetch(
            """
            SELECT chunk.article_id, article.title, chunk.content,
                   chunk.embedding <=> $2::vector AS distance
            FROM knowledge_chunks chunk
            JOIN knowledge_articles article
              ON article.id = chunk.article_id AND article.tenant_id = chunk.tenant_id
            WHERE chunk.tenant_id = $1 AND chunk.embedding_model = $4
              AND ($5::text IS NULL OR article.category = $5)
            ORDER BY chunk.embedding <=> $2::vector
            LIMIT $3
            """,
            tenant_id,
            query_embedding_literal,
            limit,
            embedding_model,
            category,
        )


async def full_text_search(
    database: Database, tenant_id: UUID, query: str, limit: int, category: str | None = None
) -> list[asyncpg.Record]:
    """Postgres full text search: matches word stems ("refunds" finds "refund"), best match first."""
    return await database.fetch(
        """
        SELECT id AS article_id, title, content, ts_rank(search_text, plainto_tsquery('english', $2)) AS rank
        FROM knowledge_articles
        WHERE tenant_id = $1 AND search_text @@ plainto_tsquery('english', $2)
          AND ($4::text IS NULL OR category = $4)
        ORDER BY rank DESC
        LIMIT $3
        """,
        tenant_id,
        query,
        limit,
        category,
    )


async def full_text_search_any_word(
    database: Database, tenant_id: UUID, query: str, limit: int, category: str | None = None
) -> list[asyncpg.Record]:
    """Like full_text_search, but one matching word is enough; more matching words rank higher.

    A caller's long spoken question rarely has all its words in one article.
    """
    return await database.fetch(
        """
        WITH question AS (
            SELECT replace(plainto_tsquery('english', $2)::text, ' & ', ' | ')::tsquery AS any_word
        )
        SELECT id AS article_id, title, content, ts_rank(search_text, any_word) AS rank
        FROM knowledge_articles, question
        WHERE tenant_id = $1 AND search_text @@ any_word
          AND ($4::text IS NULL OR category = $4)
        ORDER BY rank DESC
        LIMIT $3
        """,
        tenant_id,
        query,
        limit,
        category,
    )


async def simple_text_search(
    database: Database, tenant_id: UUID, query: str, limit: int, category: str | None = None
) -> list[asyncpg.Record]:
    """Last fallback (e.g. the query was only stop words or part of a word)."""
    pattern = f"%{query}%"
    return await database.fetch(
        """
        SELECT id AS article_id, title, content, 0.0 AS rank
        FROM knowledge_articles
        WHERE tenant_id = $1 AND (title ILIKE $2 OR content ILIKE $2)
          AND ($4::text IS NULL OR category = $4)
        ORDER BY created_at DESC
        LIMIT $3
        """,
        tenant_id,
        pattern,
        limit,
        category,
    )
