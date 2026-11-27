"""
Tenant isolation test: one tenant must never read or use another tenant's data.

This test needs the real Postgres (localhost:5440) with migration 003 applied.
If it is not reachable it is SKIPPED, so `pytest` still works without Docker.

Story:
  1. acme creates a customer (with its own API key).
  2. globex (with ITS key) asks for that customer -> 404, not in its list,
     cannot schedule a call job for it, cannot put it in a campaign.
  3. globex may still have its OWN customer with the same phone number.
"""

import asyncio
import os
import random

import asyncpg
import pytest

# Tests should not try to export traces to a collector that is not running.
os.environ.setdefault("TELEMETRY_ENABLED", "false")

from fastapi.testclient import TestClient  # noqa: E402

from shared.config import get_settings  # noqa: E402

ACME_HEADERS = {"X-Api-Key": "acme-dev-key"}
GLOBEX_HEADERS = {"X-Api-Key": "globex-dev-key"}


async def _database_is_ready(database_url: str) -> bool:
    """True when Postgres answers and migration 003 (campaigns table) is applied."""
    try:
        connection = await asyncpg.connect(database_url, timeout=3)
    except (OSError, asyncpg.PostgresError, asyncio.TimeoutError):
        return False
    try:
        campaigns_table = await connection.fetchval("SELECT to_regclass('public.campaigns')")
        return campaigns_table is not None
    finally:
        await connection.close()


async def _delete_customers(database_url: str, customer_ids: list[str]) -> None:
    connection = await asyncpg.connect(database_url, timeout=3)
    try:
        await connection.execute("DELETE FROM customers WHERE id = ANY($1::uuid[])", customer_ids)
    finally:
        await connection.close()


@pytest.fixture(scope="module")
def api_client():
    database_url = get_settings().database_url
    if not asyncio.run(_database_is_ready(database_url)):
        pytest.skip("Postgres with migration 003 is not available (start docker compose to run this test)")

    from services.api_service.main import app

    with TestClient(app) as client:
        yield client


@pytest.fixture()
def acme_customer(api_client):
    """A fresh acme customer with a random phone number, deleted after the test."""
    phone_number = "+1999" + "".join(random.choice("0123456789") for _ in range(7))
    response = api_client.post(
        "/api/customers",
        json={"full_name": "Isolation Test", "phone_number": phone_number},
        headers=ACME_HEADERS,
    )
    assert response.status_code == 201, response.text
    customer = response.json()
    created_ids = [customer["id"]]

    yield customer, created_ids

    asyncio.run(_delete_customers(get_settings().database_url, created_ids))


def test_owner_tenant_can_read_its_customer(api_client, acme_customer):
    customer, _ = acme_customer
    response = api_client.get(f"/api/customers/{customer['id']}", headers=ACME_HEADERS)
    assert response.status_code == 200
    assert response.json()["tenant_id"] == "00000000-0000-0000-0000-000000000001"


def test_other_tenant_gets_404_for_the_customer(api_client, acme_customer):
    customer, _ = acme_customer
    assert api_client.get(f"/api/customers/{customer['id']}", headers=GLOBEX_HEADERS).status_code == 404
    assert api_client.get(f"/api/customers/{customer['id']}/calls", headers=GLOBEX_HEADERS).status_code == 404
    consent = api_client.patch(
        f"/api/customers/{customer['id']}/consent", json={"do_not_call": True}, headers=GLOBEX_HEADERS
    )
    assert consent.status_code == 404


def test_other_tenant_does_not_see_the_customer_in_its_list(api_client, acme_customer):
    customer, _ = acme_customer
    response = api_client.get("/api/customers", params={"limit": 500}, headers=GLOBEX_HEADERS)
    assert response.status_code == 200
    globex_ids = [item["id"] for item in response.json()]
    assert customer["id"] not in globex_ids
    assert all(item["tenant_id"] == "00000000-0000-0000-0000-000000000002" for item in response.json())


def test_other_tenant_cannot_schedule_a_call_or_campaign_for_the_customer(api_client, acme_customer):
    customer, _ = acme_customer
    call_job = api_client.post(
        "/api/call-jobs",
        json={"customer_id": customer["id"], "reason": "should never be dialed"},
        headers=GLOBEX_HEADERS,
    )
    assert call_job.status_code == 404

    campaign = api_client.post(
        "/api/campaigns",
        json={"name": "steal", "reason": "should never be created", "customer_ids": [customer["id"]]},
        headers=GLOBEX_HEADERS,
    )
    assert campaign.status_code == 404


def test_both_tenants_may_have_a_customer_with_the_same_phone_number(api_client, acme_customer):
    customer, created_ids = acme_customer
    response = api_client.post(
        "/api/customers",
        json={"full_name": "Same Phone Other Tenant", "phone_number": customer["phone_number"]},
        headers=GLOBEX_HEADERS,
    )
    assert response.status_code == 201, response.text
    created_ids.append(response.json()["id"])
    assert response.json()["id"] != customer["id"]


def test_requests_without_a_key_are_rejected(api_client):
    assert api_client.get("/api/customers").status_code == 401
    assert api_client.get("/api/customers", headers={"X-Api-Key": "not-a-real-key"}).status_code == 401
