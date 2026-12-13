"""
HMAC-SHA256 webhook signatures.

Commerce and payment providers sign every webhook body with a shared
secret. We recompute the signature and compare in constant time, so a
forged or modified body is rejected. Header format: "sha256=<hex digest>".
"""

import hashlib
import hmac

SIGNATURE_PREFIX = "sha256="


def sign_body(raw_body: bytes, secret: str) -> str:
    """Build the signature header value for a body (used by senders, e.g. commerce-mock)."""
    digest = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return SIGNATURE_PREFIX + digest


def signature_is_valid(raw_body: bytes, signature_header: str, secret: str) -> bool:
    """True only if the header matches the body. Empty secret or header never matches (fail closed)."""
    if not secret or not signature_header:
        return False
    expected = sign_body(raw_body, secret)
    return hmac.compare_digest(expected.encode(), signature_header.strip().encode())
