"""Unit tests for the start-up re-embedding of knowledge articles (fake database, hashing embeddings)."""

import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

from services.api_service.knowledge import repository
from services.api_service.knowledge.service import KnowledgeService
from shared.config import Settings
from shared.embeddings.hashing_provider import HashingEmbeddingProvider


class FakeDatabase:
    """Only what KnowledgeService needs: a transaction() context manager."""

    @asynccontextmanager
    async def transaction(self):
        yield "fake-connection"


def make_article(content: str) -> dict:
    return {"id": uuid4(), "tenant_id": uuid4(), "title": "Refund policy", "content": content}


def install_fake_repository(monkeypatch, articles_needing_work: list[dict]) -> dict:
    """Pretend the table holds `articles_needing_work`; record what the service writes."""
    written = {"deleted": [], "inserted": [], "queried_models": []}

    async def list_articles_needing_embeddings(database, tenant_id, embedding_model, limit):
        written["queried_models"].append(embedding_model)
        indexed_ids = {article_id for article_id, _model in written["inserted"]}
        remaining = [article for article in articles_needing_work if article["id"] not in indexed_ids]
        return remaining[:limit]

    async def delete_chunks_of_article(connection, tenant_id, article_id):
        written["deleted"].append(article_id)

    async def insert_chunk(connection, tenant_id, article_id, chunk_index, content, embedding_literal, model):
        written["inserted"].append((article_id, model))

    monkeypatch.setattr(repository, "list_articles_needing_embeddings", list_articles_needing_embeddings)
    monkeypatch.setattr(repository, "delete_chunks_of_article", delete_chunks_of_article)
    monkeypatch.setattr(repository, "insert_chunk", insert_chunk)
    return written


def make_service() -> KnowledgeService:
    return KnowledgeService(FakeDatabase(), Settings(), HashingEmbeddingProvider(dimensions=384))


def test_reindex_replaces_chunks_and_stores_the_model_name(monkeypatch):
    articles = [make_article("Refunds are paid within 30 days."), make_article("Shipping takes three days.")]
    written = install_fake_repository(monkeypatch, articles)

    count = asyncio.run(make_service().reindex_articles_needing_embeddings(tenant_id=None, batch_size=1))

    assert count == 2
    assert written["deleted"] == [articles[0]["id"], articles[1]["id"]]
    assert {model for _article_id, model in written["inserted"]} == {"hashing-384"}
    assert set(written["queried_models"]) == {"hashing-384"}


def test_reindex_stops_for_articles_that_give_no_chunks(monkeypatch):
    empty_article = make_article("   ")  # no chunks -> would match "no chunks" forever
    written = install_fake_repository(monkeypatch, [empty_article])

    count = asyncio.run(make_service().reindex_articles_needing_embeddings(tenant_id=None))

    assert count == 1
    assert written["inserted"] == []
    assert len(written["queried_models"]) == 2  # first pass + one pass that finds nothing new
