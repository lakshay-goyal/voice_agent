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

from services.api_service.artifacts import service
from services.api_service.artifacts.schemas import CallArtifactOut
from services.api_service.dependencies import TenantContext, get_database, require_tenant
from shared.database.connection import Database
from shared.storage import StorageProvider, create_storage_provider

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
    try:
        return await service.list_call_artifacts(database, tenant.tenant_id, call_id)
    except service.CallNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/artifacts/{artifact_id}/download")
async def download_artifact(
    artifact_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
    storage: StorageProvider = Depends(get_storage_provider),
) -> Response:
    try:
        artifact = await service.download_artifact(database, tenant.tenant_id, artifact_id, storage)
    except (service.ArtifactNotFoundError, service.ArtifactFileMissingError) as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return Response(
        content=artifact.data,
        media_type=artifact.content_type,
        headers={"Content-Disposition": f'attachment; filename="{artifact.file_name}"'},
    )
