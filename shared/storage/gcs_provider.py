"""
GcsStorageProvider - Google Cloud Storage (OPTIONAL adapter).

The `google-cloud-storage` package lives in requirements-gcp.txt, not in
requirements.txt: the local stack runs with the local folder or MinIO.

Two ways to run it:

  1. Real Google Cloud Storage
        pip install -r requirements-gcp.txt
        STORAGE_PROVIDER=gcs  STORAGE_BUCKET=<your bucket>  GCS_PROJECT_ID=<project>
        credentials via GOOGLE_APPLICATION_CREDENTIALS / workload identity, as usual

  2. Local emulator (fake-gcs-server, `docker compose --profile emulators up -d fake-gcs`)
        STORAGE_PROVIDER=gcs  GCS_ENDPOINT_URL=http://localhost:4443
     The emulator needs no login, so we use AnonymousCredentials and point the
     client at the emulator URL. The bucket is created on first use.

The Google client is blocking, so every call runs in `asyncio.to_thread`.
The import happens inside __init__, so this file can be imported (and the
other providers used) even when the package is missing.
"""

import asyncio

from shared.config import Settings
from shared.storage.base import (
    StorageObjectNotFoundError,
    StorageProvider,
    StoredObject,
    validate_storage_key,
)
from shared.telemetry.logging_setup import get_logger

logger = get_logger(__name__)

EMULATOR_DEFAULT_PROJECT = "voice-agent-local"


class GcsStorageProvider(StorageProvider):
    """Stores objects in one Google Cloud Storage bucket (settings.storage_bucket)."""

    def __init__(self, settings: Settings):
        try:
            from google.api_core import exceptions as google_exceptions
            from google.cloud import storage as google_storage
        except ImportError as error:
            raise RuntimeError(
                "STORAGE_PROVIDER=gcs needs the 'google-cloud-storage' package. "
                "Install it with: pip install -r requirements-gcp.txt"
            ) from error

        self._not_found_error = google_exceptions.NotFound
        self._conflict_error = google_exceptions.Conflict
        self.bucket_name = settings.storage_bucket
        self.client = create_gcs_client(settings, google_storage)
        self.bucket = self.client.bucket(self.bucket_name)
        self._bucket_ready = False
        self._bucket_lock = asyncio.Lock()

    async def _ensure_bucket(self) -> None:
        """Create the bucket once if it is missing (the lock stops two uploads racing)."""
        if self._bucket_ready:
            return
        async with self._bucket_lock:
            if self._bucket_ready:
                return
            bucket_exists = await asyncio.to_thread(self.bucket.exists)
            if not bucket_exists:
                try:
                    await asyncio.to_thread(self.client.create_bucket, self.bucket_name)
                    logger.info("storage bucket created", extra={"bucket": self.bucket_name})
                except self._conflict_error:
                    pass  # someone else created it a moment ago: fine
            self._bucket_ready = True

    async def put_object(self, key: str, data: bytes, content_type: str) -> StoredObject:
        validate_storage_key(key)
        await self._ensure_bucket()
        blob = self.bucket.blob(key)
        await asyncio.to_thread(blob.upload_from_string, data, content_type=content_type)
        return StoredObject(key=key, size_bytes=len(data), content_type=content_type)

    async def get_object(self, key: str) -> bytes:
        validate_storage_key(key)
        await self._ensure_bucket()
        blob = self.bucket.blob(key)
        try:
            return await asyncio.to_thread(blob.download_as_bytes)
        except self._not_found_error:
            raise StorageObjectNotFoundError(key) from None

    async def delete_object(self, key: str) -> None:
        validate_storage_key(key)
        await self._ensure_bucket()
        blob = self.bucket.blob(key)
        try:
            await asyncio.to_thread(blob.delete)
        except self._not_found_error:
            return  # already gone: deleting is idempotent

    async def exists(self, key: str) -> bool:
        validate_storage_key(key)
        await self._ensure_bucket()
        blob = self.bucket.blob(key)
        return await asyncio.to_thread(blob.exists)


def create_gcs_client(settings: Settings, google_storage):
    """
    Real GCS: default credentials. Emulator (GCS_ENDPOINT_URL set): anonymous
    credentials + the emulator's URL as API endpoint.
    """
    if not settings.gcs_endpoint_url:
        return google_storage.Client(project=settings.gcs_project_id or None)

    from google.auth.credentials import AnonymousCredentials

    logger.info("using a Cloud Storage emulator", extra={"endpoint": settings.gcs_endpoint_url})
    return google_storage.Client(
        project=settings.gcs_project_id or EMULATOR_DEFAULT_PROJECT,
        credentials=AnonymousCredentials(),
        client_options={"api_endpoint": settings.gcs_endpoint_url},
    )
