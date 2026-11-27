"""
Password hashing with scrypt (Python standard library, no extra package).

WHY scrypt: it is deliberately slow AND memory hungry, so an attacker who
steals the users table cannot try billions of guesses per second.

Stored format (one text column, everything needed to verify later):
    scrypt$<n>$<r>$<p>$<salt base64>$<hash base64>
Keeping n/r/p in the string means we can raise the cost later and old
hashes still verify.
"""

import base64
import hashlib
import hmac
import os

SCHEME = "scrypt"
COST_N = 16384      # CPU/memory cost (must be a power of 2)
BLOCK_SIZE_R = 8
PARALLELISM_P = 1
SALT_BYTES = 16
HASH_BYTES = 32

# Upper bound for n read from the database, so a corrupted row cannot make
# one login use gigabytes of memory.
MAX_ACCEPTED_COST_N = 2 ** 17
MAX_MEMORY_BYTES = 256 * 1024 * 1024


def _scrypt(password: str, salt: bytes, cost_n: int, block_size_r: int, parallelism_p: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=cost_n,
        r=block_size_r,
        p=parallelism_p,
        dklen=HASH_BYTES,
        maxmem=MAX_MEMORY_BYTES,
    )


def hash_password(password: str) -> str:
    """Return the text to store in users.password_hash. A new random salt every time."""
    salt = os.urandom(SALT_BYTES)
    password_hash = _scrypt(password, salt, COST_N, BLOCK_SIZE_R, PARALLELISM_P)
    salt_text = base64.b64encode(salt).decode("ascii")
    hash_text = base64.b64encode(password_hash).decode("ascii")
    return f"{SCHEME}${COST_N}${BLOCK_SIZE_R}${PARALLELISM_P}${salt_text}${hash_text}"


def verify_password(password: str, stored_hash: str) -> bool:
    """True when `password` matches. A malformed stored hash simply returns False."""
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != SCHEME:
        return False
    try:
        cost_n = int(parts[1])
        block_size_r = int(parts[2])
        parallelism_p = int(parts[3])
        salt = base64.b64decode(parts[4], validate=True)
        expected_hash = base64.b64decode(parts[5], validate=True)
    except ValueError:
        return False
    if cost_n < 2 or cost_n > MAX_ACCEPTED_COST_N or block_size_r < 1 or parallelism_p < 1:
        return False

    try:
        received_hash = _scrypt(password, salt, cost_n, block_size_r, parallelism_p)
    except ValueError:
        return False
    # compare_digest takes the same time however many bytes match (no timing leak).
    return hmac.compare_digest(received_hash, expected_hash)


# Used when the email is unknown: we still run one scrypt so "unknown user" and
# "wrong password" take about the same time and cannot be told apart.
DUMMY_PASSWORD_HASH = hash_password("dummy-password-never-matches")
