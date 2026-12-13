"""
Unit tests for API authentication (Application API "Tenant auth").

No database needed: a tiny fake database answers the two lookups that
`require_tenant` makes.
"""

import asyncio
import hashlib
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException

from services.api_service.dependencies import (
    TenantContext,
    hash_api_key,
    require_platform_admin,
    require_tenant,
)
from services.api_service.tenants.service import API_KEY_PREFIX, generate_api_key

ACME_TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
ADMIN_KEY = "test-admin-key"


class FakeDatabase:
    """Knows exactly one API key (acme-dev-key) and one tenant (acme)."""

    async def fetchrow(self, query: str, key_hash: str):
        if key_hash == hash_api_key("acme-dev-key"):
            return {"tenant_id": ACME_TENANT_ID}
        return None

    async def fetchval(self, query: str, tenant_id: UUID):
        return 1 if tenant_id == ACME_TENANT_ID else None


def make_request():
    """Just enough of a FastAPI Request: request.app.state.database / settings."""
    state = SimpleNamespace(database=FakeDatabase(), settings=SimpleNamespace(admin_api_key=ADMIN_KEY))
    return SimpleNamespace(app=SimpleNamespace(state=state))


def resolve(x_api_key: str = "", x_admin_key: str = "", x_tenant_id: str = "") -> TenantContext:
    return asyncio.run(require_tenant(make_request(), x_api_key, x_admin_key, x_tenant_id))


def test_hash_api_key_is_sha256_hex_and_matches_the_migration():
    # Migration 002 stores encode(sha256('acme-dev-key'), 'hex') - same value.
    assert hash_api_key("acme-dev-key") == hashlib.sha256(b"acme-dev-key").hexdigest()
    assert len(hash_api_key("x")) == 64
    assert hash_api_key("a") != hash_api_key("b")


def test_valid_tenant_key_gives_that_tenant_without_admin_rights():
    context = resolve(x_api_key="acme-dev-key")
    assert context == TenantContext(tenant_id=ACME_TENANT_ID, is_platform_admin=False)


def test_unknown_tenant_key_is_rejected():
    with pytest.raises(HTTPException) as error:
        resolve(x_api_key="wrong-key")
    assert error.value.status_code == 401


def test_no_credentials_is_rejected():
    with pytest.raises(HTTPException) as error:
        resolve()
    assert error.value.status_code == 401


def test_platform_admin_must_name_the_tenant():
    context = resolve(x_admin_key=ADMIN_KEY, x_tenant_id=str(ACME_TENANT_ID))
    assert context.tenant_id == ACME_TENANT_ID
    assert context.is_platform_admin is True

    with pytest.raises(HTTPException) as missing_tenant:
        resolve(x_admin_key=ADMIN_KEY)
    assert missing_tenant.value.status_code == 400

    with pytest.raises(HTTPException) as unknown_tenant:
        resolve(x_admin_key=ADMIN_KEY, x_tenant_id="00000000-0000-0000-0000-000000000099")
    assert unknown_tenant.value.status_code == 404


def test_wrong_admin_key_is_rejected_even_with_a_tenant_id():
    with pytest.raises(HTTPException) as error:
        resolve(x_admin_key="guess", x_tenant_id=str(ACME_TENANT_ID))
    assert error.value.status_code == 401


def test_platform_only_endpoints_fail_closed():
    with pytest.raises(HTTPException):
        require_platform_admin(make_request(), "")
    with pytest.raises(HTTPException):
        require_platform_admin(make_request(), "acme-dev-key")  # a tenant key is not an admin key
    require_platform_admin(make_request(), ADMIN_KEY)  # does not raise


def test_generated_api_keys_are_random_and_prefixed():
    first_key = generate_api_key()
    second_key = generate_api_key()
    assert first_key.startswith(API_KEY_PREFIX)
    assert first_key != second_key
    assert len(first_key) > 40
