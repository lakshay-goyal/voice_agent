"""
Recall order, embedding-outage fallback and isolation of customer memories.

The combine rule needs nothing; the rest needs the local Postgres (rows are rolled back).
"""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import pytest

from shared.config import Settings
from shared.customer_memory import memory_repository
from shared.customer_memory.recall import combine_memories, recall_memories
from shared.embeddings import to_pgvector_literal
from shared.embeddings.hashing_provider import HashingEmbeddingProvider
from tests.rollback_database import insert_customer, insert_tenant, rollback_database

SETTINGS = Settings(_env_file=None, embedding_provider="hashing")
OUTAGE_SETTINGS = Settings(
    _env_file=None,
    embedding_provider="openai",
    openai_api_key="key",
    openai_base_url="http://127.0.0.1:9/v1",
)
NOW = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
HASHING = HashingEmbeddingProvider()


async def remember(database, tenant_id, customer_id, content, days_ago, model=HASHING.model_name):
    """model=None saves the memory without a vector."""
    vector = to_pgvector_literal(HASHING.embed_one(content)) if model else None
    return await memory_repository.insert_memory(
        database,
        tenant_id,
        customer_id,
        "note",
        content,
        f"note:{uuid4()}",
        vector,
        model,
        NOW - timedelta(days=days_ago),
    )


@pytest.mark.parametrize(
    "similar,without_vector,limit,expected",
    [
        (["a", "b", "c", "d"], ["x", "y", "z"], 4, ["a", "b", "x", "y"]),
        (["a", "b", "c", "d"], ["x"], 4, ["a", "b", "c", "x"]),
        (["a"], ["x", "y", "z", "w"], 4, ["a", "x", "y", "z"]),
        (["a", "b"], [], 4, ["a", "b"]),
        (["a"], ["x"], 1, ["a"]),
        ([], ["x"], 1, ["x"]),
    ],
)
def test_rows_without_a_vector_get_at_most_half_unless_places_are_free(
    similar, without_vector, limit, expected
):
    assert combine_memories(similar, without_vector, limit) == expected


def test_question_ranks_by_meaning_and_still_shows_memories_without_a_usable_vector():
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            customer = await insert_customer(database, tenant)
            await remember(database, tenant, customer, "broken blender returned", 90)
            await remember(database, tenant, customer, "asked about opening hours", 2)
            await remember(database, tenant, customer, "asked about gift cards", 1)
            await remember(database, tenant, customer, "no vector", 5, model=None)
            await remember(database, tenant, customer, "old model", 9, model="another-model")
            memories = await recall_memories(database, SETTINGS, tenant, customer, "broken blender", 3)
            assert memories[0] == {
                "date": "2026-09-02",
                "kind": "note",
                "content": "broken blender returned",
            }
            assert [m["content"] for m in memories][-1] == "no vector"
            everything = await recall_memories(database, SETTINGS, tenant, customer, "broken blender", 10)
            assert len(everything) == 5

    asyncio.run(scenario())


@pytest.mark.parametrize("settings,query", [(SETTINGS, None), (SETTINGS, "  "), (OUTAGE_SETTINGS, "blender")])
def test_without_question_or_embedding_service_the_newest_come_first(settings, query):
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            customer = await insert_customer(database, tenant)
            await remember(database, tenant, customer, "blender", 30)
            await remember(database, tenant, customer, "newest", 1)
            await remember(database, tenant, customer, "middle", 5, model=None)
            memories = await recall_memories(database, settings, tenant, customer, query, 2)
            assert [memory["content"] for memory in memories] == ["newest", "middle"]

    asyncio.run(scenario())


def test_other_customers_and_other_tenants_are_never_recalled():
    async def scenario():
        async with rollback_database() as database:
            tenant, other_tenant = await insert_tenant(database), await insert_tenant(database)
            customer = await insert_customer(database, tenant)
            await remember(database, tenant, await insert_customer(database, tenant), "neighbour", 1)
            await remember(database, tenant, customer, "mine", 1)
            for query in (None, "mine neighbour"):
                mine = await recall_memories(database, SETTINGS, tenant, customer, query, 10)
                assert [memory["content"] for memory in mine] == ["mine"]
                assert await recall_memories(database, SETTINGS, other_tenant, customer, query, 10) == []
            assert await recall_memories(database, SETTINGS, tenant, None, None, 10) == []

    asyncio.run(scenario())


def test_same_source_is_remembered_once():
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            customer = await insert_customer(database, tenant)
            arguments = (database, tenant, customer, "call_summary", "text", "call:1", None, None)
            assert await memory_repository.insert_memory(*arguments) is not None
            assert await memory_repository.insert_memory(*arguments) is None
            assert len(await recall_memories(database, SETTINGS, tenant, customer, None, 10)) == 1

    asyncio.run(scenario())
