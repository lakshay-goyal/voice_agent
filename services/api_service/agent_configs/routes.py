"""
Tenant endpoints for agent configurations (prompt, voice, tools).

Routes stay thin: they resolve the tenant, call AgentConfigService and turn
its errors into HTTP status codes.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from services.api_service.agent_configs import repository
from services.api_service.agent_configs.cache import AgentConfigCache
from services.api_service.agent_configs.dependencies import get_agent_config_cache
from services.api_service.agent_configs.schemas import (
    AgentConfigCreate,
    AgentConfigOut,
    AgentConfigUpdate,
    AgentConfigVersionOut,
)
from services.api_service.agent_configs.service import (
    AgentConfigNotFoundError,
    AgentConfigService,
    DuplicateAgentConfigNameError,
)
from services.api_service.dependencies import (
    TenantContext,
    get_database,
    get_settings_from_app,
    require_tenant,
    require_writer,
)
from shared.config import Settings
from shared.database.connection import Database

router = APIRouter(prefix="/api/agent-configs", tags=["agent-configs"])


def get_agent_config_service(
    database: Database = Depends(get_database),
    cache: AgentConfigCache = Depends(get_agent_config_cache),
    settings: Settings = Depends(get_settings_from_app),
) -> AgentConfigService:
    return AgentConfigService(database, cache, settings.service_name)


@router.post("", response_model=AgentConfigOut, status_code=201)
async def create_agent_config(
    body: AgentConfigCreate,
    tenant: TenantContext = Depends(require_writer),
    service: AgentConfigService = Depends(get_agent_config_service),
):
    try:
        return await service.create_config(tenant.tenant_id, body)
    except DuplicateAgentConfigNameError:
        raise HTTPException(status_code=409, detail="An agent config with this name already exists")


@router.get("", response_model=list[AgentConfigOut])
async def list_agent_configs(
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    rows = await repository.list_agent_configs(database, tenant.tenant_id)
    return [dict(row) for row in rows]


@router.get("/{agent_config_id}", response_model=AgentConfigOut)
async def get_agent_config(
    agent_config_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    database: Database = Depends(get_database),
):
    row = await repository.get_agent_config(database, tenant.tenant_id, agent_config_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Agent config not found")
    return dict(row)


@router.put("/{agent_config_id}", response_model=AgentConfigOut)
async def update_agent_config(
    agent_config_id: UUID,
    body: AgentConfigUpdate,
    tenant: TenantContext = Depends(require_writer),
    service: AgentConfigService = Depends(get_agent_config_service),
):
    try:
        return await service.update_config(tenant.tenant_id, agent_config_id, body)
    except AgentConfigNotFoundError:
        raise HTTPException(status_code=404, detail="Agent config not found")
    except DuplicateAgentConfigNameError:
        raise HTTPException(status_code=409, detail="An agent config with this name already exists")


@router.post("/{agent_config_id}/activate", response_model=AgentConfigOut)
async def activate_agent_config(
    agent_config_id: UUID,
    tenant: TenantContext = Depends(require_writer),
    service: AgentConfigService = Depends(get_agent_config_service),
):
    try:
        return await service.activate_config(tenant.tenant_id, agent_config_id)
    except AgentConfigNotFoundError:
        raise HTTPException(status_code=404, detail="Agent config not found")


@router.get("/{agent_config_id}/versions", response_model=list[AgentConfigVersionOut])
async def list_agent_config_versions(
    agent_config_id: UUID,
    tenant: TenantContext = Depends(require_tenant),
    service: AgentConfigService = Depends(get_agent_config_service),
):
    try:
        return await service.list_versions(tenant.tenant_id, agent_config_id)
    except AgentConfigNotFoundError:
        raise HTTPException(status_code=404, detail="Agent config not found")
