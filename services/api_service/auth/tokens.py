"""
Access tokens (JWT, HS256) for logged-in users.

A JWT is a signed JSON document. We sign it with `jwt_secret`; anyone who
changes a single character (e.g. role "viewer" -> "owner") breaks the
signature and the token is rejected.

Claims we put in:
  sub        user id
  tenant_id  the user's tenant (the API never trusts a tenant from the body)
  role       owner | admin | viewer
  iat / exp  issued-at / expiry (jwt_ttl_minutes later)

Safety rules enforced in `decode_access_token`:
  - only HS256 is accepted (blocks the classic "alg: none" trick and algorithm swaps)
  - exp, iat, sub, tenant_id and role are required, expired tokens are rejected
  - an empty secret is a configuration error: we never issue or accept tokens then
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt

from services.api_service.auth.roles import ALL_ROLES

ALGORITHM = "HS256"
REQUIRED_CLAIMS = ["exp", "iat", "sub", "tenant_id", "role"]


class TokenConfigurationError(Exception):
    """jwt_secret is empty - tokens can be neither issued nor checked."""


class InvalidTokenError(Exception):
    """The token is expired, tampered with, signed with another key or malformed."""


@dataclass(frozen=True)
class AccessTokenClaims:
    """Carry the trusted user, tenant, and role decoded from a verified token."""

    user_id: UUID
    tenant_id: UUID
    role: str
    expires_at: datetime


@dataclass(frozen=True)
class IssuedToken:
    """Pair a newly signed token with the lifetime returned to the login client."""

    access_token: str
    expires_in_seconds: int


def create_access_token(
    secret: str,
    ttl_minutes: int,
    user_id: UUID,
    tenant_id: UUID,
    role: str,
    now: datetime | None = None,
) -> IssuedToken:
    """Sign a new token. Raises TokenConfigurationError when no secret is configured."""
    if not secret:
        raise TokenConfigurationError("jwt_secret is empty; refusing to issue tokens")
    if role not in ALL_ROLES:
        raise ValueError(f"unknown role {role!r}")

    issued_at = now or datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(minutes=ttl_minutes)
    claims = {
        "sub": str(user_id),
        "tenant_id": str(tenant_id),
        "role": role,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(claims, secret, algorithm=ALGORITHM)
    return IssuedToken(access_token=token, expires_in_seconds=ttl_minutes * 60)


def decode_access_token(token: str, secret: str) -> AccessTokenClaims:
    """Check signature + expiry and return the claims. Raises InvalidTokenError on any problem."""
    if not secret:
        raise TokenConfigurationError("jwt_secret is empty; refusing to accept tokens")
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],  # never read the algorithm from the token itself
            options={"require": REQUIRED_CLAIMS},
        )
        user_id = UUID(claims["sub"])
        tenant_id = UUID(claims["tenant_id"])
    except (jwt.PyJWTError, ValueError, TypeError) as error:
        raise InvalidTokenError(type(error).__name__) from error

    role = claims["role"]
    if role not in ALL_ROLES:
        raise InvalidTokenError("unknown role")
    return AccessTokenClaims(
        user_id=user_id,
        tenant_id=tenant_id,
        role=role,
        expires_at=datetime.fromtimestamp(claims["exp"], tz=timezone.utc),
    )
