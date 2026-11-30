"""Read call files only after checking their tenant-owned database reference and storage key."""

from dataclasses import dataclass
from uuid import UUID

from services.api_service.artifacts import repository
from shared.database.connection import Database
from shared.storage import StorageObjectNotFoundError, StorageProvider
from shared.telemetry import get_logger, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class CallNotFoundError(LookupError):
    """The requested call is missing or belongs to another tenant."""


class ArtifactNotFoundError(LookupError):
    """The file reference is missing or outside the caller's tenant."""


class ArtifactFileMissingError(LookupError):
    """The database reference exists but storage no longer has its file."""


@dataclass(frozen=True)
class DownloadedArtifact:
    """File contents and metadata needed by the HTTP download response."""

    data: bytes
    content_type: str
    file_name: str


async def list_call_artifacts(database: Database, tenant_id: UUID, call_id: UUID) -> list[dict]:
    if not await repository.call_belongs_to_tenant(database, tenant_id, call_id):
        raise CallNotFoundError("Call not found")
    rows = await repository.list_call_artifacts(database, tenant_id, call_id)
    return [dict(row) for row in rows]


async def download_artifact(
    database: Database, tenant_id: UUID, artifact_id: UUID, storage: StorageProvider
) -> DownloadedArtifact:
    artifact = await repository.get_artifact(database, tenant_id, artifact_id)
    if artifact is None:
        raise ArtifactNotFoundError("Artifact not found")

    storage_key = artifact["storage_key"]
    # Defence in depth: a reference must point inside this tenant's own folder.
    if not storage_key.startswith(f"tenants/{tenant_id}/"):
        logger.error(
            "artifact key outside tenant folder",
            extra={"tenant_id": str(tenant_id), "artifact_id": str(artifact_id)},
        )
        raise ArtifactNotFoundError("Artifact not found")

    with tracer.start_as_current_span("artifacts.download") as span:
        span.set_attribute("artifact.id", str(artifact_id))
        span.set_attribute("artifact.kind", artifact["kind"])
        try:
            data = await storage.get_object(storage_key)
        except StorageObjectNotFoundError as error:
            logger.warning(
                "artifact reference without stored object",
                extra={"tenant_id": str(tenant_id), "artifact_id": str(artifact_id)},
            )
            raise ArtifactFileMissingError("Artifact file is missing from storage") from error

    logger.info(
        "artifact downloaded",
        extra={"tenant_id": str(tenant_id), "artifact_id": str(artifact_id), "size_bytes": len(data)},
    )
    return DownloadedArtifact(
        data=data,
        content_type=artifact["content_type"],
        file_name=storage_key.rsplit("/", 1)[-1],
    )
