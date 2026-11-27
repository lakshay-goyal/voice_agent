"""
Tenant-scoped endpoints for call artifacts ("Cloud Storage" box in the diagram).

  GET /api/calls/{call_id}/artifacts          -> references (key, size, type) of the call's files
  GET /api/artifacts/{artifact_id}/download   -> the file itself

Diagram note: "Artifact upload/download is performed by application code;
the database stores references". So the download goes through THIS code:
we look the reference up (tenant-scoped), read the bytes from storage and
send them back. The client never gets a direct storage URL or credentials.

Another tenant's call / artifact answers 404 (not 403), so we do not even
reveal that it exists.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from services.api_service.artifacts import repository
from services.api_service.artifacts.schemas import CallArtifactOut
from services.api_service.dependencies import TenantContext, get_database, require_tenant
from shared.database.connection import Database
from shared.storage import StorageObjectNotFoundError, StorageProvider, create_storage_provider
from shared.telemetry import get_logger, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)

router = APIRouter(prefix="/api", tags=["artifacts"])


def get_storage_provider(request: Request) -> StorageProvider:
    """
    One storage provider per API process, created the first time it is needed
    and kept on app.state (so e.g. the MinIO bucket check runs only once).
    """
    storage = getattr(request.app.state, "storage_provider", None)
    if storage is None:
        storage = create_storage_provider(request.app.state.settings)
        request.app.state.storage_provider = storage
    return storage


@router.get("/calls/{call_id}/artifacts", response_model=list[CallArtifactOut])
async def list_call_artifacts(
    call_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    if not await repository.call_belongs_to_tenant(database, tenant.tenant_id, call_id):
        raise HTTPException(status_code=404, detail="Call not found")
    rows = await repository.list_call_artifacts(database, tenant.tenant_id, call_id)
    return [dict(row) for row in rows]


@router.get("/artifacts/{artifact_id}/download")
async def download_artifact(
    artifact_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
    storage: StorageProvider = Depends(get_storage_provider),
) -> Response:
    artifact = await repository.get_artifact(database, tenant.tenant_id, artifact_id)
    if artifact is None:
        raise HTTPException(status_code=404, detail="Artifact not found")

    storage_key = artifact["storage_key"]
    # Defence in depth: a reference must point inside this tenant's own folder.
    if not storage_key.startswith(f"tenants/{tenant.tenant_id}/"):
        logger.error("artifact key outside tenant folder", extra={"tenant_id": str(tenant.tenant_id),
                                                                  "artifact_id": str(artifact_id)})
        raise HTTPException(status_code=404, detail="Artifact not found")

    with tracer.start_as_current_span("artifacts.download") as span:
        span.set_attribute("artifact.id", str(artifact_id))
        span.set_attribute("artifact.kind", artifact["kind"])
        try:
            data = await storage.get_object(storage_key)
        except StorageObjectNotFoundError:
            logger.warning("artifact reference without stored object",
                           extra={"tenant_id": str(tenant.tenant_id), "artifact_id": str(artifact_id)})
            raise HTTPException(status_code=404, detail="Artifact file is missing from storage")

    file_name = storage_key.rsplit("/", 1)[-1]
    logger.info("artifact downloaded", extra={"tenant_id": str(tenant.tenant_id), "artifact_id": str(artifact_id),
                                              "size_bytes": len(data)})
    return Response(
        content=data,
        media_type=artifact["content_type"],
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )
