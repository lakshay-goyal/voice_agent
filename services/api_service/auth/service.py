"""
Login and user creation rules.

Login story:
  1. too many recent failures for this tenant+email?   -> LoginRateLimitedError (HTTP 429)
  2. find the ACTIVE user in the ACTIVE tenant by slug + email
  3. check the password (scrypt runs in a worker thread so it never blocks the event loop)
  4. unknown user and wrong password raise the SAME error (no "this email exists" leak),
     and an unknown user still runs one scrypt so the timing is the same too
  5. success -> last_login_at = now(), return a signed JWT
"""

import asyncio
import time
from collections import deque
from uuid import UUID

import asyncpg

from services.api_service.auth import repository
from services.api_service.auth.metrics import AUTH_LOGINS_TOTAL, AUTH_USERS_CREATED_TOTAL
from services.api_service.auth.passwords import DUMMY_PASSWORD_HASH, hash_password, verify_password
from services.api_service.auth.roles import can_create_role
from services.api_service.auth.tokens import IssuedToken, TokenConfigurationError, create_access_token
from shared.config import Settings
from shared.database.connection import Database
from shared.telemetry import get_logger, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class InvalidCredentialsError(Exception):
    """Unknown tenant, unknown email, inactive user or wrong password (deliberately one error)."""


class LoginRateLimitedError(Exception):
    """Too many failed attempts for this tenant + email in the time window."""


class RoleNotAllowedError(Exception):
    """The caller may not create a user with the requested role."""


class DuplicateUserEmailError(Exception):
    """The tenant already has an account using this email address."""


async def get_user_email(database: Database, tenant_id: UUID, user_id: UUID | None) -> str | None:
    """API-key callers have no user account; signed-in callers see only their tenant's account."""
    if user_id is None:
        return None
    user = await repository.get_user(database, tenant_id, user_id)
    return user["email"] if user is not None else None


async def list_users(database: Database, tenant_id: UUID) -> list[dict]:
    """Return public user columns; password hashes stay inside the repository."""
    return [dict(row) for row in await repository.list_users(database, tenant_id)]


class LoginAttemptLimiter:
    """
    Remembers recent FAILED logins per (tenant slug, email) in memory.

    Simple on purpose: it lives in one API process, so with several API
    replicas each one counts separately, and a restart forgets everything.
    It still stops a single client from guessing passwords quickly.
    """

    def __init__(self, max_failures: int = 5, window_seconds: float = 900.0):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = {}

    @staticmethod
    def make_key(tenant_slug: str, email: str) -> str:
        return f"{tenant_slug.strip().lower()}|{email.strip().lower()}"

    def _recent_failures(self, key: str, now: float) -> deque[float]:
        failures = self._failures.get(key, deque())
        while failures and now - failures[0] > self.window_seconds:
            failures.popleft()
        if failures:
            self._failures[key] = failures
        else:
            self._failures.pop(key, None)
        return failures

    def is_blocked(self, key: str, now: float | None = None) -> bool:
        current_time = time.monotonic() if now is None else now
        return len(self._recent_failures(key, current_time)) >= self.max_failures

    def record_failure(self, key: str, now: float | None = None) -> None:
        current_time = time.monotonic() if now is None else now
        failures = self._recent_failures(key, current_time)
        failures.append(current_time)
        self._failures[key] = failures

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


async def login(
    database: Database,
    settings: Settings,
    limiter: LoginAttemptLimiter,
    tenant_slug: str,
    email: str,
    password: str,
) -> IssuedToken:
    """Check the credentials and return a signed access token (see module docstring)."""
    with tracer.start_as_current_span("auth.login"):
        limiter_key = LoginAttemptLimiter.make_key(tenant_slug, email)
        if limiter.is_blocked(limiter_key):
            AUTH_LOGINS_TOTAL.labels(outcome="rate_limited").inc()
            logger.warning("login blocked by attempt limiter", extra={"tenant_slug": tenant_slug})
            raise LoginRateLimitedError()

        user = await repository.find_active_user_for_login(database, tenant_slug, email.strip())
        stored_hash = user["password_hash"] if user is not None else DUMMY_PASSWORD_HASH
        password_ok = await asyncio.to_thread(verify_password, password, stored_hash)

        if user is None or not password_ok:
            limiter.record_failure(limiter_key)
            AUTH_LOGINS_TOTAL.labels(outcome="invalid_credentials").inc()
            # No email in the log (PII); the tenant slug is enough to spot an attack.
            logger.info("login failed", extra={"tenant_slug": tenant_slug})
            raise InvalidCredentialsError()

        try:
            token = create_access_token(
                settings.jwt_secret, settings.jwt_ttl_minutes, user["id"], user["tenant_id"], user["role"]
            )
        except TokenConfigurationError:
            AUTH_LOGINS_TOTAL.labels(outcome="misconfigured").inc()
            logger.error("JWT_SECRET is empty; cannot issue tokens")
            raise

        limiter.reset(limiter_key)
        await repository.record_successful_login(database, user["tenant_id"], user["id"])
        AUTH_LOGINS_TOTAL.labels(outcome="success").inc()
        logger.info(
            "login succeeded",
            extra={"tenant_id": str(user["tenant_id"]), "user_id": str(user["id"]), "role": user["role"]},
        )
        return token


async def create_user(
    database: Database, tenant_id: UUID, actor_role: str, email: str, password: str, role: str
) -> dict:
    """Create a user in the caller's tenant, translating role and uniqueness failures."""
    if not can_create_role(actor_role, role):
        raise RoleNotAllowedError()
    with tracer.start_as_current_span("auth.create_user"):
        password_hash = await asyncio.to_thread(hash_password, password)
        try:
            row = await repository.insert_user(database, tenant_id, email.strip(), password_hash, role)
        except asyncpg.UniqueViolationError as error:
            raise DuplicateUserEmailError() from error
    AUTH_USERS_CREATED_TOTAL.labels(role=role).inc()
    logger.info("user created", extra={"tenant_id": str(tenant_id), "user_id": str(row["id"]), "role": role})
    return dict(row)
