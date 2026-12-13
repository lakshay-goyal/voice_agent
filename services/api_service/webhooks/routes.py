"""
Public endpoint that Vapi (or the voice simulator) calls - "Application API / Vapi ingress".

The route only checks the shared secret, parses JSON and maps errors to HTTP codes.
All decisions are made in handlers.py.
"""

import json

from fastapi import APIRouter, Depends, HTTPException, Request

from services.api_service.dependencies import (
    get_database,
    get_settings_from_app,
    get_tool_gateway,
    verify_vapi_secret,
)
from services.api_service.tools.gateway import ToolGateway
from services.api_service.webhooks.handlers import InvalidWebhookError, VapiWebhookHandler
from services.api_service.webhooks.tenant_resolver import UnknownTenantError
from shared.config import Settings
from shared.database.connection import Database

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/vapi", dependencies=[Depends(verify_vapi_secret)])
async def receive_vapi_webhook(
    request: Request,
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_settings_from_app),
    tool_gateway: ToolGateway = Depends(get_tool_gateway),
):
    try:
        body = await request.json()
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Body must be JSON")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")

    # Built by the agent-config feature at start-up; None if it is not wired (falls back to SQL).
    agent_config_cache = getattr(request.app.state, "agent_config_cache", None)

    handler = VapiWebhookHandler(database, settings, tool_gateway, agent_config_cache)
    try:
        return await handler.handle(body)
    except InvalidWebhookError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except UnknownTenantError:
        # assistant-request for a number no tenant owns: refuse the call.
        raise HTTPException(status_code=403, detail="Unknown phone number")
