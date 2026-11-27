"""Unit tests for HMAC webhook signatures (shared/security/signatures.py)."""

import hashlib
import hmac

from shared.security.signatures import sign_body, signature_is_valid

SECRET = "test-secret"
BODY = b'{"event_id": "evt_1", "type": "order.shipped"}'


def test_sign_body_is_sha256_hmac_with_prefix():
    expected_digest = hmac.new(SECRET.encode(), BODY, hashlib.sha256).hexdigest()
    assert sign_body(BODY, SECRET) == "sha256=" + expected_digest


def test_valid_signature_is_accepted():
    assert signature_is_valid(BODY, sign_body(BODY, SECRET), SECRET)


def test_surrounding_whitespace_in_header_is_ignored():
    assert signature_is_valid(BODY, "  " + sign_body(BODY, SECRET) + " ", SECRET)


def test_modified_body_is_rejected():
    signature = sign_body(BODY, SECRET)
    assert not signature_is_valid(BODY.replace(b"shipped", b"delayed"), signature, SECRET)


def test_wrong_secret_is_rejected():
    assert not signature_is_valid(BODY, sign_body(BODY, "other-secret"), SECRET)


def test_empty_secret_or_header_fails_closed():
    assert not signature_is_valid(BODY, sign_body(BODY, ""), "")
    assert not signature_is_valid(BODY, "", SECRET)


def test_digest_without_prefix_is_rejected():
    bare_digest = hmac.new(SECRET.encode(), BODY, hashlib.sha256).hexdigest()
    assert not signature_is_valid(BODY, bare_digest, SECRET)
