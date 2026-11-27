"""
Tenant-scoped endpoints: which tools may this tenant's agents use?

The tenant comes from the API key (require_tenant), never from the body.
"""

from fastapi import APIRouter, Depends, HTTPException, status

from services.api_service.dependencies import TenantContext, get_database, require_tenant, require_writer
from services.api_service.tool_permissions.schemas import ToolPermissionOut, ToolPermissionsUpdate
from services.api_service.tool_permissions.service import ToolPermissionService, UnknownToolError
from shared.database.connection import Database

router = APIRouter(prefix="/api/tool-permissions", tags=["tool-permissions"])


def get_tool_permission_service(database: Database = Depends(get_database)) -> ToolPermissionService:
    return ToolPermissionService(database)


@router.get("", response_model=list[ToolPermissionOut])
async def list_tool_permissions(
    tenant: TenantContext = Depends(require_tenant),
    service: ToolPermissionService = Depends(get_tool_permission_service),
):
    return await service.list_permissions(tenant.tenant_id)


@router.put("", response_model=list[ToolPermissionOut])
async def update_tool_permissions(
    body: ToolPermissionsUpdate,
    tenant: TenantContext = Depends(require_writer),
    service: ToolPermissionService = Depends(get_tool_permission_service),
):
    try:
        return await service.update_permissions(tenant.tenant_id, body.permissions)
    except UnknownToolError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error))
