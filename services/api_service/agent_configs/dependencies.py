"""FastAPI dependency that hands routes the shared AgentConfigCache (created in main.py lifespan)."""

from fastapi import Request

from services.api_service.agent_configs.cache import AgentConfigCache


def get_agent_config_cache(request: Request) -> AgentConfigCache:
    return request.app.state.agent_config_cache
