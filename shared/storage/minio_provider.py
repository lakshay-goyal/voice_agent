"""
MinioStorageProvider - S3-compatible object storage (the `minio` service in docker-compose).

MinIO speaks the same API as Amazon S3 / Google Cloud Storage's XML API, so
this is the closest local twin of real "Cloud Storage".

The official `minio` client is blocking (it waits on the network), so every
call runs in `asyncio.to_thread`. The bucket is created the first time we
need it ("lazily"), so the service can start before MinIO is ready.
"""

import asyncio
import io

from minio import Minio
from minio.error import S3Error

from shared.config import Settings
from shared.storage.base import (
    StorageObjectNotFoundError,
    StorageProvider,
    StoredObject,
    validate_storage_key,
)
from shared.telemetry.logging_setup import get_logger

logger = get_logger(__name__)

# S3 error codes that mean "this object is not there".
MISSING_OBJECT_ERROR_CODES = ("NoSuchKey", "NoSuchObject", "NoSuchBucket")


class MinioStorageProvider(StorageProvider):
    """Stores objects in one MinIO bucket (settings.storage_bucket)."""

    def __init__(self, settings: Settings):
        self.bucket_name = settings.storage_bucket
        self.client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )
        self._bucket_ready = False
        self._bucket_lock = asyncio.Lock()

    async def _ensure_bucket(self) -> None:
        """Create the bucket once. The lock stops two parallel uploads from both creating it."""
        if self._bucket_ready:
            return
        async with self._bucket_lock:
            if self._bucket_ready:
                return
            bucket_exists = await asyncio.to_thread(self.client.bucket_exists, self.bucket_name)
            if not bucket_exists:
                await asyncio.to_thread(self.client.make_bucket, self.bucket_name)
                logger.info("storage bucket created", extra={"bucket": self.bucket_name})
            self._bucket_ready = True

    async def put_object(self, key: str, data: bytes, content_type: str) -> StoredObject:
        validate_storage_key(key)
        await self._ensure_bucket()
        await asyncio.to_thread(
            self.client.put_object,
            self.bucket_name,
            key,
            io.BytesIO(data),
            len(data),
            content_type=content_type,
        )
        return StoredObject(key=key, size_bytes=len(data), content_type=content_type)

    async def get_object(self, key: str) -> bytes:
        validate_storage_key(key)
        await self._ensure_bucket()
        try:
            return await asyncio.to_thread(self._read_object_blocking, key)
        except S3Error as error:
            if error.code in MISSING_OBJECT_ERROR_CODES:
                raise StorageObjectNotFoundError(key) from None
            raise

    def _read_object_blocking(self, key: str) -> bytes:
        response = self.client.get_object(self.bucket_name, key)
        try:
            return response.read()
        finally:
            # Always give the HTTP connection back to the pool.
            response.close()
            response.release_conn()

    async def delete_object(self, key: str) -> None:
        validate_storage_key(key)
        await self._ensure_bucket()
        await asyncio.to_thread(self.client.remove_object, self.bucket_name, key)

    async def exists(self, key: str) -> bool:
        validate_storage_key(key)
        await self._ensure_bucket()
        try:
            await asyncio.to_thread(self.client.stat_object, self.bucket_name, key)
        except S3Error as error:
            if error.code in MISSING_OBJECT_ERROR_CODES:
                return False
            raise
        return True
