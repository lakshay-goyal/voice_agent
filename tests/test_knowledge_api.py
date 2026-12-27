"""
Knowledge API: re-index route, article categories and tenant isolation over HTTP.

Needs the local Postgres (rows are rolled back); skipped when it is not running.
"""

import asyncio
import os
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest
from fastapi import FastAPI

from scripts import seed_data
from services.api_service.dependencies import TenantContext, require_tenant
from services.api_service.knowledge.routes import router
from shared.config import Settings
from tests.rollback_database import insert_tenant, rollback_database

ARTICLES = "/api/knowledge-articles"


def make_client(database, tenant_id, tmp_path, role="admin") -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(router)
    app.state.database = database
    app.state.settings = Settings(
        _env_file=None,
        embedding_provider="hashing",
        storage_provider="local",
        storage_local_root=str(tmp_path),
    )
    app.dependency_overrides[require_tenant] = lambda: TenantContext(tenant_id=tenant_id, role=role)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")


async def insert_article_without_chunks(database, tenant_id, title="Old article"):
    return await database.fetchval(
        "INSERT INTO knowledge_articles (tenant_id, title, content) VALUES ($1, $2, 'Some text') RETURNING id",
        tenant_id,
        title,
    )


def test_reindex_embeds_only_the_callers_articles(tmp_path):
    async def scenario():
        async with rollback_database() as database:
            tenant, other_tenant = await insert_tenant(database), await insert_tenant(database)
            article_id = await insert_article_without_chunks(database, tenant)
            other_id = await insert_article_without_chunks(database, other_tenant)
            async with make_client(database, tenant, tmp_path) as client:
                response = await client.post(f"{ARTICLES}/reindex")
                assert response.status_code == 200
                assert response.json() == {"indexed_articles": 1}
                assert (await client.post(f"{ARTICLES}/reindex")).json() == {"indexed_articles": 0}
            rows = await database.fetch(
                "SELECT article_id FROM knowledge_chunks WHERE article_id = ANY($1::uuid[])",
                [article_id, other_id],
            )
            assert [row["article_id"] for row in rows] == [article_id]

    asyncio.run(scenario())


def test_category_is_saved_returned_and_filtered(tmp_path):
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            async with make_client(database, tenant, tmp_path) as client:
                help_article = await client.post(ARTICLES, json={"title": "How to", "content": "Click."})
                policy = await client.post(
                    ARTICLES, json={"title": "Refunds", "content": "30 days.", "category": "policy"}
                )
                upload = await client.post(
                    f"{ARTICLES}/upload",
                    files={"file": ("privacy.md", b"We never sell data.", "text/markdown")},
                    data={"category": "policy"},
                )
                assert [r.status_code for r in (help_article, policy, upload)] == [201, 201, 201]
                assert [r.json()["category"] for r in (help_article, policy, upload)] == [
                    "help",
                    "policy",
                    "policy",
                ]
                policies = (await client.get(ARTICLES, params={"category": "policy"})).json()
                assert {article["title"] for article in policies} == {"Refunds", "privacy.md"}
                assert len((await client.get(ARTICLES)).json()) == 3

    asyncio.run(scenario())


def test_unknown_category_is_rejected_everywhere(tmp_path):
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            article_id = await insert_article_without_chunks(database, tenant)
            async with make_client(database, tenant, tmp_path) as client:
                responses = [
                    await client.post(ARTICLES, json={"title": "a", "content": "b", "category": "secret"}),
                    await client.post(
                        f"{ARTICLES}/upload",
                        files={"file": ("a.txt", b"text", "text/plain")},
                        data={"category": "secret"},
                    ),
                    await client.get(ARTICLES, params={"category": "secret"}),
                    await client.patch(f"{ARTICLES}/{article_id}", json={"category": "secret"}),
                ]
                assert [response.status_code for response in responses] == [422] * 4
                assert len((await client.get(ARTICLES)).json()) == 1

    asyncio.run(scenario())


def test_old_article_can_become_a_policy_but_only_by_its_own_tenant(tmp_path):
    async def scenario():
        async with rollback_database() as database:
            tenant, other_tenant = await insert_tenant(database), await insert_tenant(database)
            article_id = await insert_article_without_chunks(database, tenant)
            url, body = f"{ARTICLES}/{article_id}", {"category": "policy"}
            async with make_client(database, other_tenant, tmp_path) as client:
                assert (await client.patch(url, json=body)).status_code == 404
            async with make_client(database, tenant, tmp_path, role="viewer") as client:
                assert (await client.patch(url, json=body)).status_code == 403
            async with make_client(database, tenant, tmp_path) as client:
                assert (await client.get(ARTICLES)).json()[0]["category"] == "help"
                response = await client.patch(url, json=body)
                assert response.status_code == 200 and response.json()["category"] == "policy"
                assert (await client.patch(f"{ARTICLES}/{uuid4()}", json=body)).status_code == 404

    asyncio.run(scenario())


@pytest.mark.parametrize("path", ["", "/reindex"])
def test_viewer_cannot_write_articles(path, tmp_path):
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            async with make_client(database, tenant, tmp_path, role="viewer") as client:
                response = await client.post(ARTICLES + path, json={"title": "a", "content": "b"})
                assert response.status_code == 403

    asyncio.run(scenario())


class ThreadToApiTransport(httpx.BaseTransport):
    """The seed script is synchronous; it runs in a thread and hands its requests to this event loop."""

    def __init__(self, api_client: httpx.AsyncClient, event_loop):
        self.api_client, self.event_loop = api_client, event_loop

    def handle_request(self, request):
        call = self.api_client.request(
            request.method, str(request.url), content=request.read(), headers=request.headers
        )
        response = asyncio.run_coroutine_threadsafe(call, self.event_loop).result(timeout=20)
        return httpx.Response(response.status_code, content=response.content)


def test_seeding_an_older_database_twice_upgrades_its_articles_without_duplicates(tmp_path):
    seed_articles = seed_data.ACME_SEED["articles"]

    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            old_id = await insert_article_without_chunks(database, tenant, title="Refund policy")
            async with make_client(database, tenant, tmp_path) as client:
                transport = ThreadToApiTransport(client, asyncio.get_running_loop())

                def seed_articles_once():
                    with httpx.Client(base_url="http://api/api", transport=transport) as seed_client:
                        for article in seed_articles:
                            seed_data.create_or_find_article(seed_client, article)

                await asyncio.to_thread(seed_articles_once)
                await asyncio.to_thread(seed_articles_once)
                saved = (await client.get(ARTICLES)).json()

            assert {article["title"]: article["category"] for article in saved} == {
                article["title"]: article.get("category", "help") for article in seed_articles
            }
            assert len(saved) == len(seed_articles)
            assert str(old_id) in {article["id"] for article in saved}

    asyncio.run(scenario())
