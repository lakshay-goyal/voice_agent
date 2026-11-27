"""
Login and user management endpoints.

  POST /api/auth/login   {tenant_slug, email, password} -> {access_token, token_type, expires_in}
  GET  /api/auth/me      who am I (works with a JWT or an API key)
  GET  /api/users        list the tenant's users      (owner / admin)
  POST /api/users        create a user in the tenant  (owner / admin; only an owner may create an owner)

The tenant for /api/users always comes from require_tenant (token or API key),
never from the request body. password_hash is never returned.
"""

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status

from services.api_service.auth import repository, service
from services.api_service.auth.roles import can_manage_users
from services.api_service.auth.schemas import LoginRequest, MeOut, TokenResponse, UserCreate, UserOut
from services.api_service.auth.tokens import TokenConfigurationError
from services.api_service.dependencies import (
    TenantContext,
    get_database,
    get_settings_from_app,
    require_tenant,
    require_writer,
)
from shared.config import Settings
from shared.database.connection import Database

router = APIRouter(tags=["auth"])

# One limiter per API process (see LoginAttemptLimiter docstring).
login_attempt_limiter = service.LoginAttemptLimiter(max_failures=5, window_seconds=900)


def require_user_manager(tenant: TenantContext = Depends(require_tenant)) -> TenantContext:
    """Only owners and admins may see or create user accounts."""
    if not can_manage_users(tenant.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only owners and admins manage users")
    return tenant


@router.post("/api/auth/login", response_model=TokenResponse)
async def login(
    body: LoginRequest,
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_settings_from_app),
):
    try:
        token = await service.login(
            database, settings, login_attempt_limiter, body.tenant_slug, body.email, body.password
        )
    except service.LoginRateLimitedError:
        raise HTTPException(status_code=429, detail="Too many failed logins, try again later")
    except service.InvalidCredentialsError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid tenant, email or password")
    except TokenConfigurationError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Login is not configured")
    return TokenResponse(access_token=token.access_token, expires_in=token.expires_in_seconds)


@router.get("/api/auth/me", response_model=MeOut)
async def who_am_i(
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    email = None
    if tenant.user_id is not None:
        user = await repository.get_user(database, tenant.tenant_id, tenant.user_id)
        email = user["email"] if user is not None else None
    return MeOut(
        tenant_id=tenant.tenant_id,
        role=tenant.role,
        user_id=tenant.user_id,
        email=email,
        is_platform_admin=tenant.is_platform_admin,
    )


@router.get("/api/users", response_model=list[UserOut])
async def list_users(
    tenant: TenantContext = Depends(require_user_manager),
    database: Database = Depends(get_database),
):
    return [dict(row) for row in await repository.list_users(database, tenant.tenant_id)]


@router.post("/api/users", response_model=UserOut, status_code=201)
async def create_user(
    body: UserCreate,
    tenant: TenantContext = Depends(require_writer),
    database: Database = Depends(get_database),
):
    if not can_manage_users(tenant.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only owners and admins manage users")
    try:
        return await service.create_user(
            database, tenant.tenant_id, tenant.role, body.email, body.password, body.role
        )
    except service.RoleNotAllowedError:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an owner may create another owner")
    except asyncpg.UniqueViolationError:
        raise HTTPException(status_code=409, detail="A user with this email already exists in this tenant")
