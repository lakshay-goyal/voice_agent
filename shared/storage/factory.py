"""
FACTORY for storage providers ("Cloud Storage" box in the diagram).

    STORAGE_PROVIDER=local (default) -> LocalStorageProvider (folder STORAGE_LOCAL_ROOT)
    STORAGE_PROVIDER=minio           -> MinioStorageProvider (MINIO_* settings, bucket STORAGE_BUCKET)
    STORAGE_PROVIDER=gcs             -> GcsStorageProvider   (optional, needs google-cloud-storage)

The MinIO and GCS classes are imported only inside their branch, so the
local provider keeps working even where those client libraries are not
installed (e.g. a laptop running the unit tests).
"""

from shared.config import Settings
from shared.storage.base import StorageProvider
from shared.storage.local_provider import LocalStorageProvider

SUPPORTED_STORAGE_PROVIDERS = ("local", "minio", "gcs")


def create_storage_provider(settings: Settings) -> StorageProvider:
    provider_name = settings.storage_provider.lower()

    if provider_name == "local":
        return LocalStorageProvider(settings.storage_local_root)

    if provider_name == "minio":
        from shared.storage.minio_provider import MinioStorageProvider

        return MinioStorageProvider(settings)

    if provider_name == "gcs":
        from shared.storage.gcs_provider import GcsStorageProvider

        return GcsStorageProvider(settings)

    raise ValueError(
        f"Unknown STORAGE_PROVIDER '{settings.storage_provider}', expected one of {SUPPORTED_STORAGE_PROVIDERS}"
    )
