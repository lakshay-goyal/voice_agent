"""
Tenant administration logic ("tenant admin" in the diagram).

API keys: we generate a long random key, store ONLY its SHA-256 hash and
return the plain key exactly once. If the database leaks, the hashes are
useless to an attacker; if the tenant loses the key, they create a new one.
"""

import secrets
from uuid import UUID

import asyncpg

from services.api_service.tenants import repository
from services.api_service.tenants.schemas import TenantCreate
from shared.database.connection import Database
from shared.security.api_keys import hash_api_key
from shared.telemetry import get_logger

logger = get_logger(__name__)

API_KEY_PREFIX = "vk_"


class TenantNotFoundError(Exception):
    """The platform administrator selected a tenant that does not exist."""


class DuplicateTenantSlugError(Exception):
    """Another tenant already uses this public identifier."""


async def create_tenant(database: Database, body: TenantCreate) -> dict:
    """Create a tenant and report duplicate slugs without leaking database errors."""
    try:
        row = await repository.insert_tenant(database, body.model_dump())
    except asyncpg.UniqueViolationError as error:
        raise DuplicateTenantSlugError(body.slug) from error
    logger.info("Tenant created", extra={"tenant_id": str(row["id"]), "slug": row["slug"]})
    return dict(row)


async def list_tenants(database: Database) -> list[dict]:
    """List tenants for an already-authorized platform administrator."""
    return [dict(row) for row in await repository.list_tenants(database)]


def generate_api_key() -> str:
    """32 random bytes, URL safe. The prefix makes leaked keys easy to spot in code scans."""
    return API_KEY_PREFIX + secrets.token_urlsafe(32)


async def create_api_key(database: Database, tenant_id: UUID, label: str) -> dict:
    if await repository.get_tenant(database, tenant_id) is None:
        raise TenantNotFoundError(tenant_id)

    plain_key = generate_api_key()
    row = await repository.insert_api_key(database, tenant_id, hash_api_key(plain_key), label)
    # Never log the key itself - only which tenant got a new one.
    logger.info("Tenant API key created", extra={"tenant_id": str(tenant_id), "api_key_id": str(row["id"])})
    return {**dict(row), "api_key": plain_key}
