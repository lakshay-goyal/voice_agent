"""
Live API lookups - Vapi is waiting for data RIGHT NOW (diagram: "Assistant selection").

  assistant-request            -> which assistant (prompt, voice, tools) answers this inbound call?
  transfer-destination-request -> which APPROVED human number should the call be forwarded to?

LIVE note: "Load assistant config quickly" - the tenant's default config comes from the
in-memory cache (services/api_service/agent_configs/cache.py), not from the database
on every call. If no config exists we still answer with a built-in fallback, so a
caller never hears silence.
"""

from uuid import UUID

import asyncpg

from services.api_service.agent_configs import repository as agent_configs_repository
from services.api_service.agent_configs.fallback import FALLBACK_AGENT_CONFIG
from services.api_service.transfers import service as transfer_service
from services.api_service.webhooks import repository
from services.api_service.webhooks.normalizer import ProviderCallInfo
from shared.config import Settings
from shared.telemetry import get_logger

logger = get_logger(__name__)

TRANSFER_REASON_FROM_PROVIDER = "Voice runtime asked where to transfer the caller"


class LiveLookupHandler:
    """Builds the synchronous answers for assistant-request and transfer-destination-request."""

    def __init__(self, settings: Settings, agent_config_cache=None):
        # agent_config_cache: AgentConfigCache with get_default_config(tenant_id) (may be None in tests).
        self.settings = settings
        self.agent_config_cache = agent_config_cache

    # ------------------------------------------------------------------
    # assistant-request
    # ------------------------------------------------------------------

    async def load_default_config(self, connection, tenant_id: UUID) -> dict:
        """Cached tenant default -> database default -> built-in fallback."""
        if self.agent_config_cache is not None:
            config = await self.agent_config_cache.get_default_config(tenant_id)
            if config:
                return dict(config)
        else:
            row = await agent_configs_repository.get_default_agent_config(connection, tenant_id)
            if row is not None:
                return dict(row)

        logger.warning(
            "Tenant has no default agent config, using the fallback", extra={"tenant_id": str(tenant_id)}
        )
        return dict(FALLBACK_AGENT_CONFIG)

    async def find_customer_name(
        self, connection, tenant_id: UUID, call: dict, call_info: ProviderCallInfo
    ) -> str | None:
        """Prefer the name we have on file (same tenant only) over the provider's caller name."""
        if call.get("customer_id"):
            customer = await repository.find_customer_by_id(connection, tenant_id, call["customer_id"])
            if customer is not None:
                return customer["full_name"]
        return call_info.customer_name

    # ------------------------------------------------------------------
    # transfer-destination-request
    # ------------------------------------------------------------------

    async def transfer_destination_response(
        self, connection: asyncpg.Connection, tenant_id: UUID, call: dict, is_new_webhook: bool
    ) -> dict:
        """
        New webhook  -> create/re-use the call's open transfer (+ call.transfer_requested).
        Duplicate    -> answer the same number again without writing anything.
        """
        if is_new_webhook:
            try:
                result = await transfer_service.request_transfer(
                    connection,
                    tenant_id=tenant_id,
                    call_id=call["id"],
                    customer_id=call.get("customer_id"),
                    reason=TRANSFER_REASON_FROM_PROVIDER,
                    provider_tool_call_id=None,
                    source_service=self.settings.service_name,
                )
            except transfer_service.NoTransferDestinationError as error:
                return {"error": str(error)}
            destination_number = result.destination_number
        else:
            destination_number = await transfer_service.current_destination_number(
                connection, tenant_id, call["id"]
            )
            if destination_number is None:
                return {"error": "No approved human support number is configured for this business"}

        return build_destination_answer(destination_number)


def build_destination_answer(destination_number: str) -> dict:
    """The exact shape Vapi expects (docs/CONTRACTS.md "transfer-destination-request")."""
    return {
        "destination": {
            "type": "number",
            "number": destination_number,
            "message": transfer_service.TRANSFER_MESSAGE,
        }
    }
