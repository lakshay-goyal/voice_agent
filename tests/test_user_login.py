"""
User login + roles against the real Postgres (localhost:5440) with migration 014 applied.
SKIPPED when the database (or the users table) is not available, so pytest works without Docker.

Story:
  1. acme owner logs in -> the token works on GET /api/customers
  2. the acme token cannot read a globex customer (404)
  3. the acme viewer may read (200) but not write (403)
  4. a wrong password answers 401
"""

import asyncio
import os
import random

import asyncpg
import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from fastapi.testclient import TestClient  # noqa: E402

from shared.config import get_settings  # noqa: E402

DEV_PASSWORD = "change-me-now"
GLOBEX_HEADERS = {"X-Api-Key": "globex-dev-key"}


async def _database_is_ready(database_url: str) -> bool:
    """True when Postgres answers and migration 014 (users table) is applied."""
    try:
        connection = await asyncpg.connect(database_url, timeout=3)
    except (OSError, asyncpg.PostgresError, asyncio.TimeoutError):
        return False
    try:
        return await connection.fetchval("SELECT to_regclass('public.users')") is not None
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
    if not get_settings().jwt_secret:
        pytest.skip("JWT_SECRET is empty")
    if not asyncio.run(_database_is_ready(get_settings().database_url)):
        pytest.skip("Postgres with migration 014 is not available (start docker compose to run this test)")

    from services.api_service.main import app

    with TestClient(app) as client:
        yield client


def _login(client, tenant_slug: str, email: str, password: str = DEV_PASSWORD):
    return client.post(
        "/api/auth/login", json={"tenant_slug": tenant_slug, "email": email, "password": password}
    )


def _bearer(client, tenant_slug: str, email: str) -> dict:
    response = _login(client, tenant_slug, email)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer" and body["expires_in"] > 0
    return {"Authorization": "Bearer " + body["access_token"]}


@pytest.fixture()
def globex_customer(api_client):
    phone_number = "+1888" + "".join(random.choice("0123456789") for _ in range(7))
    response = api_client.post(
        "/api/customers",
        json={"full_name": "Login Test", "phone_number": phone_number},
        headers=GLOBEX_HEADERS,
    )
    assert response.status_code == 201, response.text
    customer = response.json()
    yield customer
    asyncio.run(_delete_customers(get_settings().database_url, [customer["id"]]))


def test_owner_token_works_on_customer_list(api_client):
    headers = _bearer(api_client, "acme", "owner@acme.example")
    response = api_client.get("/api/customers", params={"limit": 5}, headers=headers)
    assert response.status_code == 200
    assert all(item["tenant_id"] == "00000000-0000-0000-0000-000000000001" for item in response.json())

    me = api_client.get("/api/auth/me", headers=headers).json()
    assert me["role"] == "owner" and me["email"] == "owner@acme.example"


def test_acme_token_cannot_read_a_globex_customer(api_client, globex_customer):
    headers = _bearer(api_client, "acme", "owner@acme.example")
    assert api_client.get(f"/api/customers/{globex_customer['id']}", headers=headers).status_code == 404


def test_viewer_can_read_but_not_write(api_client):
    headers = _bearer(api_client, "acme", "viewer@acme.example")
    assert api_client.get("/api/customers", headers=headers).status_code == 200
    created = api_client.post(
        "/api/customers", json={"full_name": "Viewer Write", "phone_number": "+15550000000"}, headers=headers
    )
    assert created.status_code == 403
    assert api_client.get("/api/users", headers=headers).status_code == 403


def test_users_list_never_contains_password_hashes(api_client):
    headers = _bearer(api_client, "acme", "owner@acme.example")
    response = api_client.get("/api/users", headers=headers)
    assert response.status_code == 200
    emails = [user["email"] for user in response.json()]
    assert "owner@acme.example" in emails and "owner@globex.example" not in emails
    assert all("password_hash" not in user for user in response.json())


def test_bad_password_and_unknown_user_get_the_same_401(api_client):
    wrong_password = _login(api_client, "acme", "owner@acme.example", "wrong-password")
    unknown_user = _login(api_client, "acme", "nobody@acme.example", "wrong-password")
    wrong_tenant = _login(api_client, "globex", "owner@acme.example")
    assert wrong_password.status_code == unknown_user.status_code == wrong_tenant.status_code == 401
    assert wrong_password.json() == unknown_user.json()


def test_garbage_bearer_token_is_rejected(api_client):
    response = api_client.get("/api/customers", headers={"Authorization": "Bearer not-a-token"})
    assert response.status_code == 401
