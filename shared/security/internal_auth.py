"""
Authentication for INTERNAL HTTP calls between our own services.

The scheduler ("Cloud Scheduler") and the task queue ("Cloud Tasks") trigger
work in other services over HTTP. Those endpoints must not be callable by
anybody on the network, so callers send a shared token in the header
`X-Internal-Token` (or `Authorization: Bearer <token>` for Alertmanager).
"""

import hmac

from fastapi import Header, HTTPException, status

from shared.config import get_settings


def internal_token_is_valid(received_token: str, expected_token: str) -> bool:
    """Constant-time compare; an empty configured token never matches (fail closed)."""
    if not expected_token or not received_token:
        return False
    return hmac.compare_digest(received_token.encode(), expected_token.encode())


def require_internal_token(
    x_internal_token: str = Header(default=""),
    authorization: str = Header(default=""),
) -> None:
    """FastAPI dependency for internal routes."""
    received_token = x_internal_token
    if not received_token and authorization.lower().startswith("bearer "):
        received_token = authorization[len("bearer ") :]

    if not internal_token_is_valid(received_token, get_settings().internal_api_token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid internal token")
