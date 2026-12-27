"""Policy search returns only official policies of the caller's own tenant; needs reachable Postgres."""

import asyncio
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.api_service.knowledge.search import KnowledgeSearcher
from services.api_service.tools.search_policies import SearchPoliciesTool
from shared.embeddings import EmbeddingProvider
from tests.live_tool_support import make_test_settings, tool_scenario


class HangingEmbeddingProvider(EmbeddingProvider):
    """An embedding service that accepts the request and never answers."""

    @property
    def dimensions(self) -> int:
        return 384

    async def embed(self, texts):
        await asyncio.sleep(60)


async def add_article(database, tenant_id, title, content, category):
    await database.execute(
        "INSERT INTO knowledge_articles (tenant_id, title, content, category) VALUES ($1, $2, $3, $4)",
        tenant_id,
        title,
        content,
        category,
    )


def test_policy_question_finds_the_policy_and_not_the_help_article():
    async def run():
        async with tool_scenario() as scenario:
            tenant_id = scenario.first.tenant_id
            await add_article(
                scenario.database, tenant_id, "Refund policy", "Refunds within 30 days.", "policy"
            )
            await add_article(
                scenario.database, tenant_id, "Refund how-to", "Refunds: press the button.", "help"
            )
            result = await SearchPoliciesTool().run(scenario.context(scenario.first), {"query": "refunds"})
            assert result["found"] is True
            assert [policy["title"] for policy in result["policies"]] == ["Refund policy"]
            assert result["policies"][0]["content"] == "Refunds within 30 days."

    asyncio.run(run())


def test_without_a_query_only_the_policy_titles_are_listed():
    async def run():
        async with tool_scenario() as scenario:
            tenant_id = scenario.first.tenant_id
            await add_article(scenario.database, tenant_id, "Privacy policy", "We keep data safe.", "policy")
            await add_article(scenario.database, tenant_id, "Reset a password", "Click reset.", "help")
            for arguments in ({}, {"query": "   "}, {"query": None}):
                result = await SearchPoliciesTool().run(scenario.context(scenario.first), arguments)
                assert result == {"found": True, "policies": [{"title": "Privacy policy"}]}

    asyncio.run(run())


def test_another_tenants_policy_is_never_returned():
    async def run():
        async with tool_scenario() as scenario:
            await add_article(
                scenario.database, scenario.second.tenant_id, "Refund policy", "Refunds never.", "policy"
            )
            for arguments in ({"query": "refunds"}, {}):
                result = await SearchPoliciesTool().run(scenario.context(scenario.first), arguments)
                assert result["found"] is False
                assert result["policies"] == []
                assert result["message"]

    asyncio.run(run())


def test_unknown_caller_can_still_ask_about_policies():
    async def run():
        async with tool_scenario() as scenario:
            await add_article(
                scenario.database, scenario.first.tenant_id, "Shipping policy", "Ships in 2 days.", "policy"
            )
            context = scenario.context(scenario.first)
            context.customer_id = None
            result = await SearchPoliciesTool().run(context, {"query": "shipping"})
            assert result["found"] is True

    asyncio.run(run())


def test_hanging_embedding_service_still_gives_an_answer_well_within_the_gateway_limit():
    async def run():
        async with tool_scenario() as scenario:
            await add_article(
                scenario.database, scenario.first.tenant_id, "Refund policy", "Refunds in 30 days.", "policy"
            )
            searcher = KnowledgeSearcher(make_test_settings(), HangingEmbeddingProvider())
            async with asyncio.timeout(5):
                result = await SearchPoliciesTool(searcher).run(
                    scenario.context(scenario.first), {"query": "refunds"}
                )
            assert result["found"] is True

    asyncio.run(run())
