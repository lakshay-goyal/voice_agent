"""
Memory routes of a customer: add, list, delete, roles and tenant isolation.

Needs the local Postgres (rows are rolled back); skipped when it is not running.
"""

import asyncio
import os
from uuid import uuid4

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest
from fastapi import FastAPI

from services.api_service.customers.routes import router
from services.api_service.dependencies import TenantContext, require_tenant
from shared.config import Settings
from tests.rollback_database import insert_customer, insert_tenant, rollback_database

HASHING = {"embedding_provider": "hashing"}
OUTAGE = {
    "embedding_provider": "openai",
    "openai_api_key": "key",
    "openai_base_url": "http://127.0.0.1:9/v1",
}


def make_client(database, tenant_id, role="admin", settings=HASHING) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(router)
    app.state.database = database
    app.state.settings = Settings(_env_file=None, **settings)
    app.dependency_overrides[require_tenant] = lambda: TenantContext(tenant_id=tenant_id, role=role)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")


@pytest.mark.parametrize("settings,has_vector", [(HASHING, True), (OUTAGE, False)], ids=["ok", "outage"])
def test_note_is_saved_listed_and_deleted(settings, has_vector):
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            url = f"/api/customers/{await insert_customer(database, tenant)}/memories"
            async with make_client(database, tenant, settings=settings) as client:
                created = await client.post(url, json={"content": "  Prefers e-mail  "})
                assert created.status_code == 201
                assert (created.json()["kind"], created.json()["content"]) == ("note", "Prefers e-mail")
                stored = await database.fetchrow(
                    "SELECT embedding IS NOT NULL AS has_vector FROM customer_memories WHERE tenant_id = $1",
                    tenant,
                )
                assert stored["has_vector"] is has_vector
                assert (await client.get(url)).json() == [created.json()]
                memory_url = f"{url}/{created.json()['id']}"
                assert (await client.delete(memory_url)).status_code == 204
                assert (await client.get(url)).json() == []
                assert (await client.delete(memory_url)).status_code == 404

    asyncio.run(scenario())


def test_another_tenant_or_customer_gets_404_and_changes_nothing():
    async def scenario():
        async with rollback_database() as database:
            tenant, other_tenant = await insert_tenant(database), await insert_tenant(database)
            customer = await insert_customer(database, tenant)
            neighbour = await insert_customer(database, tenant)
            url = f"/api/customers/{customer}/memories"
            async with make_client(database, tenant) as client:
                memory_id = (await client.post(url, json={"content": "secret"})).json()["id"]
                wrong_customer = f"/api/customers/{neighbour}/memories/{memory_id}"
                assert (await client.delete(wrong_customer)).status_code == 404
                assert (await client.get(f"/api/customers/{uuid4()}/memories")).status_code == 404
            async with make_client(database, other_tenant) as client:
                assert (await client.get(url)).status_code == 404
                assert (await client.post(url, json={"content": "forged"})).status_code == 404
                assert (await client.delete(f"{url}/{memory_id}")).status_code == 404
            rows = await database.fetch(
                "SELECT content FROM customer_memories WHERE customer_id = $1", customer
            )
            assert [row["content"] for row in rows] == ["secret"]

    asyncio.run(scenario())


def test_viewer_may_read_but_not_write():
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            url = f"/api/customers/{await insert_customer(database, tenant)}/memories"
            async with make_client(database, tenant, role="viewer") as client:
                assert (await client.get(url)).status_code == 200
                assert (await client.post(url, json={"content": "x"})).status_code == 403
                assert (await client.delete(f"{url}/{uuid4()}")).status_code == 403

    asyncio.run(scenario())


@pytest.mark.parametrize("content", ["", "   ", "x" * 2001])
def test_empty_or_too_long_note_is_rejected(content):
    async def scenario():
        async with rollback_database() as database:
            tenant = await insert_tenant(database)
            url = f"/api/customers/{await insert_customer(database, tenant)}/memories"
            async with make_client(database, tenant) as client:
                assert (await client.post(url, json={"content": content})).status_code == 422

    asyncio.run(scenario())
