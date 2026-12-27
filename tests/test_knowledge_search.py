"""
Knowledge search: ranking, category filter, tenant isolation and the embedding-outage fallback.

Needs the local Postgres (rows are rolled back); skipped when it is not running.
"""

import asyncio
import os
import time

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest

from services.api_service.knowledge.search import KnowledgeSearcher
from services.api_service.knowledge.service import KnowledgeService
from services.api_service.tools.base_tool import ToolContext
from services.api_service.tools.search_knowledge_base import SearchKnowledgeBaseTool
from shared.config import Settings
from shared.embeddings.base import EmbeddingProvider
from shared.embeddings.hashing_provider import HashingEmbeddingProvider
from shared.embeddings.openai_provider import OpenAIEmbeddingProvider
from tests.rollback_database import insert_tenant, rollback_database

SETTINGS = Settings(_env_file=None, embedding_provider="hashing")
REFUND_TEXT = "You can request a refund within 30 days of delivery."


class HangingEmbeddingProvider(EmbeddingProvider):
    """An embedding service that accepts the request and never answers."""

    dimensions = 384

    async def embed(self, texts):
        await asyncio.sleep(60)


def broken_openai_provider(handler) -> OpenAIEmbeddingProvider:
    return OpenAIEmbeddingProvider(
        base_url="http://embeddings.test/v1",
        api_key="key",
        model="m",
        dimensions=384,
        max_attempts=1,
        transport=httpx.MockTransport(handler),
    )


def refuse_connection(request):
    raise httpx.ConnectError("refused")


async def add_article(database, tenant_id, title, content, category="help"):
    service = KnowledgeService(database, SETTINGS, HashingEmbeddingProvider())
    return await service.create_article(tenant_id, title, content, category)


def test_close_article_is_found_by_vector_with_a_score():
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            await add_article(database, tenant, "Refund policy", REFUND_TEXT)
            method, articles = await KnowledgeSearcher(SETTINGS).search(database, tenant, "refund policy", 3)
            assert method == "vector"
            assert articles[0]["title"] == "Refund policy" and 0.3 < articles[0]["score"] <= 1

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "provider",
    [
        broken_openai_provider(refuse_connection),
        broken_openai_provider(lambda request: httpx.Response(503)),
        broken_openai_provider(lambda request: httpx.Response(401)),
        broken_openai_provider(lambda request: httpx.Response(200, text="<html>proxy</html>")),
    ],
    ids=["refused", "http-503", "wrong-key", "not-json"],
)
def test_embedding_outage_falls_back_to_full_text(provider):
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            await add_article(database, tenant, "Refund policy", REFUND_TEXT)
            searcher = KnowledgeSearcher(SETTINGS, provider)
            method, articles = await searcher.search(database, tenant, "refunds after delivery", 3)
            assert method == "full_text"
            assert articles == [{"title": "Refund policy", "content": REFUND_TEXT}]

    asyncio.run(scenario())


SPOKEN_QUESTION = (
    "hi there I bought headphones last week and I would like to know about getting a refund please"
)


def test_long_spoken_question_finds_the_policy_during_an_embedding_outage():
    async def scenario():
        async with rollback_database() as database:
            tenant, other_tenant = await insert_tenant(database), await insert_tenant(database)
            await add_article(database, tenant, "Refund policy", REFUND_TEXT, "policy")
            await add_article(database, tenant, "Opening hours", "We are open from nine to five.", "policy")
            await add_article(database, other_tenant, "Other refund policy", "No refund at all.", "policy")
            searcher = KnowledgeSearcher(SETTINGS, broken_openai_provider(refuse_connection))
            method, articles = await searcher.search(database, tenant, SPOKEN_QUESTION, 3, "policy")
            assert method == "full_text"
            assert [article["title"] for article in articles] == ["Refund policy"]
            assert await searcher.search(database, tenant, "the & | ! 'and", 3) == ("none", [])

    asyncio.run(scenario())


def test_one_shared_word_is_not_an_answer_while_embeddings_work():
    """The loose match would hand the agent an unrelated article as if it answered the question."""

    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            await add_article(database, tenant, "Refund policy", REFUND_TEXT)
            question = "delivery drone pilots salary negotiation union contract"
            assert await KnowledgeSearcher(SETTINGS).search(database, tenant, question, 3) == ("none", [])

    asyncio.run(scenario())


def test_hanging_embedding_service_still_answers_inside_the_live_tool_limit():
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            await add_article(database, tenant, "Refund policy", REFUND_TEXT)
            started = time.monotonic()
            method, _ = await KnowledgeSearcher(SETTINGS, HangingEmbeddingProvider()).search(
                database, tenant, "refund", 3
            )
            assert method == "full_text"
            assert time.monotonic() - started < 4  # the tool gateway gives up after 8 seconds

    asyncio.run(scenario())


def test_tool_answers_when_the_configured_embedding_service_is_unreachable():
    """The whole tool with real settings: port 9 refuses connections, the default retries would take seconds."""

    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            await add_article(database, tenant, "Refund policy", REFUND_TEXT)
            settings = Settings(
                _env_file=None,
                embedding_provider="openai",
                openai_api_key="key",
                openai_base_url="http://127.0.0.1:9/v1",
            )
            context = ToolContext(database, settings, tenant, None, None, None, None)
            started = time.monotonic()
            result = await SearchKnowledgeBaseTool().run(context, {"query": "refund"})
            assert result["found"] == 1 and result["search_method"] == "full_text"
            assert time.monotonic() - started < 3

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "provider", [None, broken_openai_provider(refuse_connection)], ids=["vector", "text"]
)
def test_category_and_tenant_limit_what_is_found(provider):
    async def scenario():
        async with rollback_database() as database:
            tenant, other_tenant = await insert_tenant(database), await insert_tenant(database)
            await add_article(database, tenant, "Refund steps", "How to click the refund button.", "help")
            await add_article(database, tenant, "Refund policy", REFUND_TEXT, "policy")
            await add_article(database, other_tenant, "Refund secrets", "refund refund refund", "policy")
            searcher = KnowledgeSearcher(SETTINGS, provider)

            async def titles(tenant_id, category=None):
                _, articles = await searcher.search(database, tenant_id, "refund", 5, category)
                return {article["title"] for article in articles}

            assert await titles(tenant, "policy") == {"Refund policy"}
            assert await titles(tenant, "help") == {"Refund steps"}
            assert await titles(tenant) == {"Refund policy", "Refund steps"}
            assert await titles(other_tenant) == {"Refund secrets"}
            assert await titles(other_tenant, "help") == set()

    asyncio.run(scenario())


def test_part_of_a_word_uses_the_simple_text_search_and_blank_finds_nothing():
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            await add_article(database, tenant, "Refund policy", REFUND_TEXT, "policy")
            searcher = KnowledgeSearcher(SETTINGS)
            assert (await searcher.search(database, tenant, "efun", 3, "policy"))[0] == "simple_text"
            assert await searcher.search(database, tenant, "efun", 3, "help") == ("none", [])
            assert await searcher.search(database, tenant, "   ", 3) == ("none", [])

    asyncio.run(scenario())
