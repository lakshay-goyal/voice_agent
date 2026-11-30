"""Unit tests for JWT access tokens: expiry, tampering, alg none, wrong secret (no Docker needed)."""

import base64
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest

from services.api_service.auth.tokens import (
    InvalidTokenError,
    TokenConfigurationError,
    create_access_token,
    decode_access_token,
)

SECRET = "unit-test-secret-that-is-long-enough-for-hs256"


def _new_token(**overrides):
    values = {"secret": SECRET, "ttl_minutes": 15, "user_id": uuid4(), "tenant_id": uuid4(), "role": "admin"}
    values.update(overrides)
    return values, create_access_token(**values)


def test_round_trip_returns_the_claims():
    values, issued = _new_token()
    claims = decode_access_token(issued.access_token, SECRET)
    assert claims.user_id == values["user_id"]
    assert claims.tenant_id == values["tenant_id"]
    assert claims.role == "admin"
    assert issued.expires_in_seconds == 15 * 60


def test_expired_token_is_rejected():
    long_ago = datetime.now(timezone.utc) - timedelta(hours=2)
    _, issued = _new_token(now=long_ago)
    with pytest.raises(InvalidTokenError):
        decode_access_token(issued.access_token, SECRET)


def test_wrong_secret_is_rejected():
    _, issued = _new_token()
    with pytest.raises(InvalidTokenError):
        decode_access_token(issued.access_token, "another-secret-of-reasonable-length-xx")


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


def test_tampered_payload_is_rejected():
    _, issued = _new_token(role="viewer")
    header, payload, signature = issued.access_token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["role"] = "owner"
    forged = ".".join([header, _b64(claims), signature])
    with pytest.raises(InvalidTokenError):
        decode_access_token(forged, SECRET)


def test_alg_none_is_rejected():
    now = int(datetime.now(timezone.utc).timestamp())
    claims = {"sub": str(uuid4()), "tenant_id": str(uuid4()), "role": "owner", "iat": now, "exp": now + 600}
    unsigned = _b64({"alg": "none", "typ": "JWT"}) + "." + _b64(claims) + "."
    with pytest.raises(InvalidTokenError):
        decode_access_token(unsigned, SECRET)


def test_other_algorithm_is_rejected():
    now = int(datetime.now(timezone.utc).timestamp())
    claims = {"sub": str(uuid4()), "tenant_id": str(uuid4()), "role": "owner", "iat": now, "exp": now + 600}
    hs512_token = jwt.encode(claims, SECRET, algorithm="HS512")
    with pytest.raises(InvalidTokenError):
        decode_access_token(hs512_token, SECRET)


def test_missing_claims_and_unknown_role_are_rejected():
    now = int(datetime.now(timezone.utc).timestamp())
    without_tenant = jwt.encode({"sub": str(uuid4()), "role": "owner", "iat": now, "exp": now + 600}, SECRET)
    with pytest.raises(InvalidTokenError):
        decode_access_token(without_tenant, SECRET)
    bad_role = jwt.encode(
        {"sub": str(uuid4()), "tenant_id": str(uuid4()), "role": "superuser", "iat": now, "exp": now + 600},
        SECRET,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(bad_role, SECRET)


def test_garbage_is_rejected():
    with pytest.raises(InvalidTokenError):
        decode_access_token("not-a-jwt", SECRET)


def test_empty_secret_refuses_to_issue_or_accept():
    with pytest.raises(TokenConfigurationError):
        _new_token(secret="")
    _, issued = _new_token()
    with pytest.raises(TokenConfigurationError):
        decode_access_token(issued.access_token, "")
