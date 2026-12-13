"""Hash API keys consistently without making business services depend on HTTP dependencies."""

import hashlib


def hash_api_key(api_key: str) -> str:
    """Only this hash is stored, so a database leak does not reveal usable keys."""
    return hashlib.sha256(api_key.encode()).hexdigest()
