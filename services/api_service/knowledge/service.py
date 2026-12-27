"""
KnowledgeService - the logic behind the knowledge base API (routes stay thin).

Creating an article means three things, all saved together:
  1. the article row,
  2. its chunks + their embeddings (pgvector), so the search tool can find them,
  3. for uploaded files: the original file goes to object storage first, the
     database keeps only its KEY, and an `artifact.stored` event is written
     in the same transaction as the article.

Embeddings are computed BEFORE the transaction starts, so we never hold a
database connection while waiting for an embedding model. Every chunk stores
the name of the model that made its vector (`embedding_model`).
"""

import re
from dataclasses import dataclass
from uuid import UUID, uuid4

from services.api_service.knowledge import repository
from services.api_service.knowledge.chunking import split_into_chunks
from services.api_service.knowledge.metrics import KNOWLEDGE_CHUNKS_INDEXED_TOTAL, KNOWLEDGE_UPLOADS_TOTAL
from shared.config import Settings
from shared.database.connection import Database
from shared.embeddings import EmbeddingProvider, to_pgvector_literal
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)

MAX_UPLOAD_BYTES = 1_000_000  # 1 MB of text is a very long help document
ALLOWED_UPLOAD_CONTENT_TYPES = {"text/plain", "text/markdown", "text/x-markdown"}
ALLOWED_UPLOAD_EXTENSIONS = {".txt", ".md", ".markdown"}
SAFE_FILENAME_PATTERN = re.compile(r"[^A-Za-z0-9._-]")
# Safety stop for the start-up re-index loop (passes x batch_size articles at most).
MAX_REINDEX_PASSES = 1000


class ArticleNotFoundError(LookupError):
    """The article does not exist, or belongs to another tenant."""


class KnowledgeUploadError(ValueError):
    """The uploaded file cannot be used (wrong type, too big, not UTF-8 text)."""


async def list_articles(
    database: Database, tenant_id: UUID, limit: int, category: str | None = None
) -> list[dict]:
    """List articles without constructing storage or embedding clients for a read."""
    return [dict(row) for row in await repository.list_articles(database, tenant_id, limit, category)]


async def change_category(database: Database, tenant_id: UUID, article_id: UUID, category: str) -> dict:
    """The text does not change, so the article's chunks and vectors stay valid."""
    row = await repository.update_article_category(database, tenant_id, article_id, category)
    if row is None:
        raise ArticleNotFoundError("Knowledge article not found")
    return dict(row)


@dataclass
class PreparedChunk:
    """One chunk of an article, ready to be inserted."""

    chunk_index: int
    content: str
    embedding_literal: str


def make_safe_filename(filename: str) -> str:
    """Keep only harmless characters, so the name is safe inside a storage key."""
    name = filename.replace("\\", "/").split("/")[-1]
    name = SAFE_FILENAME_PATTERN.sub("_", name).strip("._")
    return name or "document.txt"


def detect_text_content_type(filename: str, declared_content_type: str | None) -> str:
    """
    Browsers often send 'application/octet-stream' for .md files, so the
    file extension is accepted as a second opinion.
    """
    content_type = (declared_content_type or "").split(";")[0].strip().lower()
    if content_type in ALLOWED_UPLOAD_CONTENT_TYPES:
        return content_type
    lowered_name = filename.lower()
    for extension in ALLOWED_UPLOAD_EXTENSIONS:
        if lowered_name.endswith(extension):
            return "text/markdown" if extension != ".txt" else "text/plain"
    raise KnowledgeUploadError("Only text/plain or text/markdown files (.txt, .md) can be uploaded")


class KnowledgeService:
    """Creates, uploads and (re)indexes knowledge articles for one tenant at a time."""

    def __init__(self, database: Database, settings: Settings, embedding_provider: EmbeddingProvider):
        self.database = database
        self.settings = settings
        self.embedding_provider = embedding_provider

    async def create_article(self, tenant_id: UUID, title: str, content: str, category: str = "help"):
        """Save an article typed into the API (no file)."""
        with tracer.start_as_current_span("knowledge create_article") as span:
            span.set_attribute("tenant.id", str(tenant_id))
            article_id = uuid4()
            chunks = await self._prepare_chunks(title, content)
            async with self.database.transaction() as connection:
                article = await repository.insert_article(
                    connection, tenant_id, article_id, title, content, None, category
                )
                await self._insert_chunks(connection, tenant_id, article_id, chunks)
            span.set_attribute("knowledge.chunk_count", len(chunks))
            return article

    async def upload_document(
        self,
        tenant_id: UUID,
        filename: str,
        declared_content_type: str | None,
        data: bytes,
        title: str | None,
        category: str = "help",
    ):
        """Store the original file in object storage, then save the article + chunks + event."""
        with tracer.start_as_current_span("knowledge upload_document") as span:
            span.set_attribute("tenant.id", str(tenant_id))
            try:
                content_type = detect_text_content_type(filename, declared_content_type)
                content = self._decode_upload(data)
            except KnowledgeUploadError:
                KNOWLEDGE_UPLOADS_TOTAL.labels(outcome="rejected").inc()
                raise

            safe_filename = make_safe_filename(filename)
            article_title = (title or "").strip() or safe_filename
            article_id = uuid4()

            # Imported here so the API still starts if the storage package is missing.
            from shared.storage.base import build_tenant_key
            from shared.storage.factory import create_storage_provider

            storage_key = build_tenant_key(str(tenant_id), "knowledge", str(article_id), safe_filename)
            storage = create_storage_provider(self.settings)
            # Storage cannot join a database transaction. If the database step below
            # fails we keep an unreferenced file - harmless, and better than a row
            # pointing to a file that does not exist.
            stored_object = await storage.put_object(storage_key, data, content_type)

            chunks = await self._prepare_chunks(article_title, content)
            async with self.database.transaction() as connection:
                article = await repository.insert_article(
                    connection, tenant_id, article_id, article_title, content, storage_key, category
                )
                await self._insert_chunks(connection, tenant_id, article_id, chunks)
                event = DomainEvent(
                    event_type=EventType.ARTIFACT_STORED,
                    source_service=self.settings.service_name,
                    tenant_id=str(tenant_id),
                    payload={
                        "artifact_id": str(article_id),
                        "kind": "knowledge_document",
                        "storage_key": storage_key,
                        "content_type": content_type,
                        "size_bytes": stored_object.size_bytes,
                    },
                )
                await save_event_to_outbox(connection, event)

            KNOWLEDGE_UPLOADS_TOTAL.labels(outcome="stored").inc()
            logger.info(
                "Knowledge document uploaded",
                extra={"tenant_id": str(tenant_id), "article_id": str(article_id), "size_bytes": len(data)},
            )
            return article

    async def reindex_articles_needing_embeddings(self, tenant_id: UUID | None, batch_size: int = 100) -> int:
        """
        (Re)embed articles that have no chunks, or whose chunks were made by another
        embedding model (e.g. after switching from "hashing" to the real model).
        tenant_id=None means every tenant (used once at API start-up).

        Each article is handled in its own transaction: old chunks are deleted and the
        new ones inserted together, so a search never sees a half re-indexed article.
        Re-indexed articles stop matching the query, so the loop ends by itself. An article
        whose text gives no chunks (empty) would match again, so we stop when a pass
        brings only articles we already handled.
        """
        model_name = self.embedding_provider.model_name
        handled_article_ids: set[UUID] = set()
        reindexed_count = 0
        for _ in range(MAX_REINDEX_PASSES):
            articles = await repository.list_articles_needing_embeddings(
                self.database, tenant_id, model_name, batch_size
            )
            new_articles = [article for article in articles if article["id"] not in handled_article_ids]
            if not new_articles:
                break
            for article in new_articles:
                handled_article_ids.add(article["id"])
                chunks = await self._prepare_chunks(article["title"], article["content"])
                async with self.database.transaction() as connection:
                    await repository.delete_chunks_of_article(connection, article["tenant_id"], article["id"])
                    await self._insert_chunks(connection, article["tenant_id"], article["id"], chunks)
                reindexed_count += 1
        if reindexed_count:
            logger.info(
                "Re-embedded knowledge articles",
                extra={"article_count": reindexed_count, "embedding_model": model_name},
            )
        return reindexed_count

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------

    def _decode_upload(self, data: bytes) -> str:
        if len(data) == 0:
            raise KnowledgeUploadError("The uploaded file is empty")
        if len(data) > MAX_UPLOAD_BYTES:
            raise KnowledgeUploadError(f"The file is larger than {MAX_UPLOAD_BYTES} bytes")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise KnowledgeUploadError("The file must be UTF-8 text")
        if not text.strip():
            raise KnowledgeUploadError("The uploaded file contains no text")
        return text

    async def _prepare_chunks(self, title: str, content: str) -> list[PreparedChunk]:
        chunk_texts = split_into_chunks(content)
        if not chunk_texts:
            return []
        # The title is embedded together with each chunk, because callers often
        # ask with words from the title ("refund policy").
        texts_to_embed = [f"{title}\n{chunk_text}" for chunk_text in chunk_texts]
        vectors = await self.embedding_provider.embed(texts_to_embed)
        if len(vectors) != len(chunk_texts):
            raise ValueError("the embedding provider returned a different number of vectors than texts")
        prepared = []
        for index, chunk_text in enumerate(chunk_texts):
            prepared.append(PreparedChunk(index, chunk_text, to_pgvector_literal(vectors[index])))
        return prepared

    async def _insert_chunks(
        self, connection, tenant_id: UUID, article_id: UUID, chunks: list[PreparedChunk]
    ) -> None:
        for chunk in chunks:
            await repository.insert_chunk(
                connection,
                tenant_id,
                article_id,
                chunk.chunk_index,
                chunk.content,
                chunk.embedding_literal,
                self.embedding_provider.model_name,
            )
        KNOWLEDGE_CHUNKS_INDEXED_TOTAL.inc(len(chunks))


async def index_missing_knowledge_chunks(database: Database, settings: Settings) -> None:
    """
    Run once when the API starts: embed articles that have no chunks yet, and
    re-embed articles whose chunks came from a different embedding model
    (migration 012 deleted the old 256-dimension chunks, for example).
    A failure is logged, never fatal - the search tool still has its full text fallback.
    """
    from shared.embeddings import create_embedding_provider

    try:
        service = KnowledgeService(database, settings, create_embedding_provider(settings))
        await service.reindex_articles_needing_embeddings(tenant_id=None)
    except Exception:
        logger.exception("Could not index knowledge articles at start-up")
