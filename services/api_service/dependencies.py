"""
FastAPI dependencies - small functions that routes ask for with Depends(...).

Keeping them here means routes never create database pools or check
secrets themselves; they just say what they need.

AUTHENTICATION (Application API "Tenant auth"):
  - Tenant callers send `X-Api-Key: <their key>`. We hash it (SHA-256) and look
    the hash up in `tenant_api_keys` -> that row tells us the tenant.
  - The platform operator sends `X-Admin-Key: <ADMIN_API_KEY>`. For tenant-scoped
    endpoints it must also say which tenant with `X-Tenant-Id`.
  - A logged-in person sends `Authorization: Bearer <jwt>` (from POST /api/auth/login).
    The token is signed, so its tenant_id / user id cannot be forged.

ROLES: owner | admin | viewer. API-key callers and the platform operator are
"admin" (they could already change everything before user accounts existed).
Write endpoints depend on `require_writer`, which rejects viewers with 403.
The tenant therefore always comes from a trusted lookup, never from a body field.
"""

import hashlib
import hmac
from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request, status

from services.api_service.auth.metrics import AUTH_TOKEN_REJECTIONS_TOTAL
from services.api_service.auth.repository import get_active_user_role
from services.api_service.auth.roles import ROLE_ADMIN, can_write
from services.api_service.auth.tokens import InvalidTokenError, TokenConfigurationError, decode_access_token
from services.api_service.tools.gateway import ToolGateway
from shared.config import Settings
from shared.database.connection import Database
from shared.events import EventBus


@dataclass(frozen=True)
class TenantContext:
    """Who is calling: which tenant, which role, and (for logged-in people) which user."""

    tenant_id: UUID
    is_platform_admin: bool = False
    role: str = ROLE_ADMIN          # API keys + platform operator = admin (backward compatible)
    user_id: UUID | None = None     # only set for JWT callers


def get_settings_from_app(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.database


def get_event_bus(request: Request) -> EventBus:
    return request.app.state.event_bus


def get_tool_gateway(request: Request) -> ToolGateway:
    return request.app.state.tool_gateway


def hash_api_key(api_key: str) -> str:
    """We only store this hash, so a database leak does not leak usable keys."""
    return hashlib.sha256(api_key.encode()).hexdigest()


def _secrets_match(received: str, expected: str) -> bool:
    """compare_digest takes the same time for every input, so attackers cannot guess the secret char by char."""
    if not expected or not received:
        # Fail closed: an empty secret in the config must never mean "accept everything".
        return False
    return hmac.compare_digest(received.encode(), expected.encode())


def require_platform_admin(request: Request, x_admin_key: str = Header(default="")) -> None:
    """Platform-only endpoints (tenants, dead letters) need the X-Admin-Key header."""
    expected = request.app.state.settings.admin_api_key
    if not _secrets_match(x_admin_key, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin key")


# Old name kept so existing imports keep working.
require_admin_key = require_platform_admin


async def require_tenant(
    request: Request,
    x_api_key: str = Header(default=""),
    x_admin_key: str = Header(default=""),
    x_tenant_id: str = Header(default=""),
    authorization: str = Header(default=""),
) -> TenantContext:
    """Resolve the calling tenant. Every tenant-scoped route depends on this."""
    database: Database = request.app.state.database

    if x_api_key:
        row = await database.fetchrow(
            """
            SELECT k.tenant_id
            FROM tenant_api_keys k
            JOIN tenants t ON t.id = k.tenant_id
            WHERE k.key_hash = $1 AND k.revoked_at IS NULL AND t.status = 'active'
            """,
            hash_api_key(x_api_key),
        )
        if row is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")
        return TenantContext(tenant_id=row["tenant_id"])

    if x_admin_key:
        require_platform_admin(request, x_admin_key)
        try:
            tenant_id = UUID(x_tenant_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="X-Tenant-Id header is required")
        exists = await database.fetchval("SELECT 1 FROM tenants WHERE id = $1", tenant_id)
        if not exists:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown tenant")
        return TenantContext(tenant_id=tenant_id, is_platform_admin=True)

    # isinstance: unit tests call this function directly and leave the Header() default in place.
    authorization_value = authorization if isinstance(authorization, str) else ""
    scheme, _, token = authorization_value.partition(" ")
    if scheme.lower() == "bearer" and token.strip():
        return await _tenant_from_access_token(request, database, token.strip())

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Send X-Api-Key, Authorization: Bearer <token> (or X-Admin-Key + X-Tenant-Id)",
    )


async def _tenant_from_access_token(request: Request, database: Database, token: str) -> TenantContext:
    """Check the JWT, then make sure the user AND the tenant are still active right now."""
    try:
        claims = decode_access_token(token, request.app.state.settings.jwt_secret)
    except TokenConfigurationError:
        AUTH_TOKEN_REJECTIONS_TOTAL.labels(reason="misconfigured").inc()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token login is not configured")
    except InvalidTokenError:
        AUTH_TOKEN_REJECTIONS_TOTAL.labels(reason="invalid").inc()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")

    # The role is read from the database, so a demoted or deactivated user loses
    # access immediately instead of when the token expires.
    current_role = await get_active_user_role(database, claims.tenant_id, claims.user_id)
    if current_role is None:
        AUTH_TOKEN_REJECTIONS_TOTAL.labels(reason="inactive_user_or_tenant").inc()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    return TenantContext(tenant_id=claims.tenant_id, role=current_role, user_id=claims.user_id)


def require_writer(tenant: TenantContext = Depends(require_tenant)) -> TenantContext:
    """Use on every POST / PUT / PATCH / DELETE tenant endpoint: viewers may only read."""
    if not can_write(tenant.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your role can only read data")
    return tenant


def verify_vapi_secret(request: Request, x_vapi_secret: str = Header(default="")) -> None:
    """Webhooks must carry the shared secret we gave to Vapi, otherwise anyone could fake calls."""
    expected = request.app.state.settings.vapi_webhook_secret
    if not _secrets_match(x_vapi_secret, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook secret")
