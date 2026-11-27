"""
LocalStorageProvider - "Cloud Storage" as a plain folder on disk.

The default for development and tests: no account, no server. Files live
under STORAGE_LOCAL_ROOT, e.g.
    /tmp/voice-agent-storage/tenants/<tenant_id>/calls/<call_id>/transcript.json

File operations are blocking, so each one runs in `asyncio.to_thread`
(keeps the event loop free for other events while the disk works).
"""

import asyncio
import os
import tempfile
from pathlib import Path

from shared.storage.base import (
    InvalidStorageKeyError,
    StorageObjectNotFoundError,
    StorageProvider,
    StoredObject,
    validate_storage_key,
)


class LocalStorageProvider(StorageProvider):
    """Stores objects as files below one root folder (path-traversal safe)."""

    def __init__(self, root_directory: str):
        self.root_directory = Path(root_directory).resolve()

    def _path_for_key(self, key: str) -> Path:
        """
        Turn a key into a file path INSIDE the root folder.

        validate_storage_key already rejects '..', but we also check the final,
        fully resolved path (symlinks included) as a second line of defence.
        """
        validate_storage_key(key)
        file_path = (self.root_directory / key).resolve()
        if not file_path.is_relative_to(self.root_directory):
            raise InvalidStorageKeyError(f"storage key escapes the storage root: {key!r}")
        return file_path

    async def put_object(self, key: str, data: bytes, content_type: str) -> StoredObject:
        file_path = self._path_for_key(key)
        await asyncio.to_thread(_write_file_atomically, file_path, data)
        return StoredObject(key=key, size_bytes=len(data), content_type=content_type)

    async def get_object(self, key: str) -> bytes:
        file_path = self._path_for_key(key)
        try:
            return await asyncio.to_thread(file_path.read_bytes)
        except FileNotFoundError:
            raise StorageObjectNotFoundError(key) from None

    async def delete_object(self, key: str) -> None:
        file_path = self._path_for_key(key)
        await asyncio.to_thread(_delete_file_if_present, file_path)

    async def exists(self, key: str) -> bool:
        file_path = self._path_for_key(key)
        return await asyncio.to_thread(file_path.is_file)


def _delete_file_if_present(file_path: Path) -> None:
    """Deleting a file that is already gone is fine (makes delete idempotent)."""
    file_path.unlink(missing_ok=True)


def _write_file_atomically(file_path: Path, data: bytes) -> None:
    """
    Write to a temporary file first, then rename it over the real name.

    WHY: a reader (or a crash) in the middle of a write never sees half a file.
    The rename is atomic on the same disk.
    """
    file_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_handle, temporary_name = tempfile.mkstemp(dir=file_path.parent, prefix=".upload-")
    try:
        with os.fdopen(temporary_handle, "wb") as temporary_file:
            temporary_file.write(data)
        os.replace(temporary_name, file_path)
    except BaseException:
        if os.path.exists(temporary_name):
            os.remove(temporary_name)
        raise
