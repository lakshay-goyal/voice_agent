"""
StorageProvider - the "interface" for Cloud Storage (diagram box "Cloud Storage").

The diagram note says: "Artifact upload/download is performed by application
code; the database stores references". So:
    - application code calls put_object / get_object on a StorageProvider
    - the database only keeps the object KEY (e.g. in `call_artifacts.storage_key`)

Every key starts with `tenants/<tenant_id>/` so one tenant's files can never
be mixed up with another's. Use `build_tenant_key()` to make keys; never glue
strings together by hand.

Implementations (pick one with STORAGE_PROVIDER, see factory.py):
    local  -> LocalStorageProvider  (a folder on disk, default for development)
    minio  -> MinioStorageProvider  (S3-compatible server from docker-compose)
    gcs    -> GcsStorageProvider    (Google Cloud Storage, optional)
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass

TENANT_KEY_PREFIX = "tenants"
FORBIDDEN_KEY_SEGMENTS = ("", ".", "..")


class InvalidStorageKeyError(ValueError):
    """The key could escape its folder (e.g. contains '..') or is not tenant-scoped."""


class StorageObjectNotFoundError(LookupError):
    """get_object was asked for a key that does not exist."""


@dataclass(frozen=True)
class StoredObject:
    """What we know about an object after saving it (this is what the database stores)."""

    key: str
    size_bytes: int
    content_type: str


class StorageProvider(ABC):
    """Every storage backend follows these four methods (all async)."""

    @abstractmethod
    async def put_object(self, key: str, data: bytes, content_type: str) -> StoredObject:
        """Save (or overwrite) one object. Overwriting makes retries idempotent."""

    @abstractmethod
    async def get_object(self, key: str) -> bytes:
        """Read one object. Raise StorageObjectNotFoundError if it does not exist."""

    @abstractmethod
    async def delete_object(self, key: str) -> None:
        """Delete one object. Deleting a missing object is not an error."""

    @abstractmethod
    async def exists(self, key: str) -> bool:
        """True if the object exists."""


def _split_into_segments(text: str) -> list[str]:
    """'calls/abc/transcript.json' -> ['calls', 'abc', 'transcript.json']."""
    return text.replace("\\", "/").split("/")


def validate_storage_key(key: str) -> str:
    """
    Check a key before any provider uses it and return it unchanged.

    WHY: a key like 'tenants/a/../../etc/passwd' would let one tenant read
    another tenant's files (or files outside the storage folder). We refuse:
        - keys that do not start with 'tenants/<tenant_id>/'
        - empty, '.' or '..' path segments
        - backslashes and leading slashes
    """
    if not key or "\\" in key or key.startswith("/"):
        raise InvalidStorageKeyError(f"invalid storage key: {key!r}")

    segments = key.split("/")
    for segment in segments:
        if segment in FORBIDDEN_KEY_SEGMENTS:
            raise InvalidStorageKeyError(f"invalid storage key segment in {key!r}")

    # At least: tenants / <tenant_id> / <file name>
    if len(segments) < 3 or segments[0] != TENANT_KEY_PREFIX:
        raise InvalidStorageKeyError(f"storage key must start with 'tenants/<tenant_id>/': {key!r}")
    return key


def build_tenant_key(tenant_id: str, *parts: str) -> str:
    """
    Build a tenant-scoped key:

        build_tenant_key("t1", "calls", "c1", "transcript.json")
        -> "tenants/t1/calls/c1/transcript.json"

    Any part containing '..' (or an empty segment) is rejected.
    """
    if not parts:
        raise InvalidStorageKeyError("a storage key needs at least one part after the tenant id")

    segments = [TENANT_KEY_PREFIX]
    for part in (str(tenant_id), *[str(part) for part in parts]):
        for segment in _split_into_segments(part):
            if segment in FORBIDDEN_KEY_SEGMENTS:
                raise InvalidStorageKeyError(f"invalid storage key part: {part!r}")
            segments.append(segment)

    return validate_storage_key("/".join(segments))
