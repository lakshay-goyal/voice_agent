"""
Short-lived tokens for the context agent (docs/CONTRACTS.md "Tokens").

Two tokens with two secrets, so each party can do only its own job:
  - the AGENT token proves to the Eve agent that our API sent the question;
  - the MCP token travels inside it. Eve forwards it to our MCP server but cannot
    create or change one, because only the API knows MCP_TOKEN_SECRET. A compromised
    agent deployment can therefore never reach another tenant or another call.

Both expire with the question they were made for.
"""

import math
import time
from dataclasses import dataclass, field
from uuid import UUID

import jwt

from shared.config import Settings

ALGORITHM = "HS256"
ISSUER = "voice-agent"
AGENT_AUDIENCE = "context-agent"
MCP_AUDIENCE = "support-mcp"
# E-mails may be queued only during the first part of a question's time. After that our API may
# already have given up on the agent, and the voice model sends the e-mail itself.
SEND_SHARE_OF_LIFETIME = 0.8


class InvalidContextTokenError(Exception):
    """The token is missing, expired, forged or made for something else."""


@dataclass(frozen=True)
class CallScope:
    """The one call, of one tenant, that a token gives access to."""

    tenant_id: UUID
    call_id: UUID
    # Unix time; not part of what the scope IS, so two tokens of one call compare as equal.
    may_send_until: float = field(default=0.0, compare=False)


def _create_token(secret: str, audience: str, scope: CallScope, lifetime_seconds: float, extra: dict) -> str:
    # Rounded up: a JWT expires on whole seconds and must outlive the question's deadline.
    claims = {
        "iss": ISSUER,
        "aud": audience,
        "sub": str(scope.call_id),
        "tenant_id": str(scope.tenant_id),
        "exp": math.ceil(time.time() + lifetime_seconds),
        **extra,
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def create_mcp_token(settings: Settings, scope: CallScope, lifetime_seconds: float) -> str:
    """Give access to the MCP tools of exactly one call."""
    # `exp` has whole seconds, which is too coarse here, so this limit is a claim of its own.
    may_send_until = time.time() + lifetime_seconds * SEND_SHARE_OF_LIFETIME
    return _create_token(
        settings.mcp_token_secret, MCP_AUDIENCE, scope, lifetime_seconds, {"may_send_until": may_send_until}
    )


def create_agent_token(settings: Settings, scope: CallScope, lifetime_seconds: float) -> str:
    """The bearer token our API sends to the Eve agent; it carries the MCP token to forward."""
    mcp_token = create_mcp_token(settings, scope, lifetime_seconds)
    return _create_token(
        settings.context_agent_secret, AGENT_AUDIENCE, scope, lifetime_seconds, {"mcp_token": mcp_token}
    )


def read_mcp_token(settings: Settings, token: str) -> CallScope:
    """Check signature, issuer, audience and expiry. An empty secret never accepts anything."""
    if not settings.mcp_token_secret or not token:
        raise InvalidContextTokenError("missing token")
    try:
        claims = jwt.decode(
            token,
            settings.mcp_token_secret,
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            audience=MCP_AUDIENCE,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
        return CallScope(
            tenant_id=UUID(claims["tenant_id"]),
            call_id=UUID(claims["sub"]),
            may_send_until=float(claims["may_send_until"]),
        )
    except (jwt.InvalidTokenError, KeyError, ValueError, AttributeError, TypeError) as error:
        raise InvalidContextTokenError("invalid token") from error
