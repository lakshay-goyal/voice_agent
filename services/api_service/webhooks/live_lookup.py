"""
Live API lookups - Vapi is waiting for data RIGHT NOW (diagram: "Assistant selection").

  assistant-request            -> which assistant (prompt, voice, tools) answers this inbound call?
  transfer-destination-request -> which APPROVED human number should the call be forwarded to?

LIVE note: "Load assistant config quickly" - the tenant's default config comes from the
in-memory cache (services/api_service/agent_configs/cache.py), not from the database
on every call. If no config exists we still answer with a built-in fallback, so a
caller never hears silence. Assistant selection runs before inbox + call registration;
the answer follows the stored config id, including when an insert loses a race.
"""

import asyncio
from uuid import UUID

import asyncpg

from services.api_service.agent_configs import repository as agent_configs_repository
from services.api_service.agent_configs.fallback import FALLBACK_AGENT_CONFIG
from services.api_service.tools.authorization import ToolAuthorizer
from services.api_service.transfers import service as transfer_service
from services.api_service.webhooks import repository
from services.api_service.webhooks.normalizer import ProviderCallInfo
from shared.company_context import load_company_context_or_none
from shared.config import Settings
from shared.database.connection import Database
from shared.telemetry import get_logger
from shared.voice.assistant_builder import TRANSFER_TOOL_NAME
from shared.voice.permitted_tools import keep_permitted_tools

logger = get_logger(__name__)

PERMISSION_LOOKUP_TIMEOUT_SECONDS = 1.0  # the caller hears silence until we answer
TRANSFER_REASON_FROM_PROVIDER = "Voice runtime asked where to transfer the caller"
TRANSFER_NOT_ALLOWED_ERROR = "This business does not transfer calls. Offer a callback instead."


class LiveLookupHandler:
    """Builds the synchronous answers for assistant-request and transfer-destination-request."""

    def __init__(self, settings: Settings, agent_config_cache=None):
        # Optional cache offers get_default_config(tenant_id) and get_config(tenant_id, agent_config_id).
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

    async def load_config_by_id(self, connection, tenant_id: UUID, agent_config_id: UUID) -> dict | None:
        """Read only a config accessible to the trusted tenant, through cache or DB."""
        if self.agent_config_cache is not None:
            config = await self.agent_config_cache.get_config(tenant_id, agent_config_id)
        else:
            config = await agent_configs_repository.get_agent_config(connection, tenant_id, agent_config_id)
        return dict(config) if config is not None else None

    async def load_config_for_call(self, connection, tenant_id: UUID, call: dict | None) -> dict:
        """Keep the stored selection; NULL or an unreadable id uses the tenant default chain."""
        agent_config_id = call.get("agent_config_id") if call is not None else None
        if agent_config_id is not None:
            config = await self.load_config_by_id(connection, tenant_id, agent_config_id)
            if config is not None:
                return config
            logger.warning(
                "Stored agent config is unavailable for tenant, using the default chain",
                extra={"tenant_id": str(tenant_id), "agent_config_id": str(agent_config_id)},
            )
        return await self.load_default_config(connection, tenant_id)

    async def find_customer_name(
        self, connection, tenant_id: UUID, call: dict, call_info: ProviderCallInfo
    ) -> str | None:
        """Prefer the name we have on file (same tenant only) over the provider's caller name."""
        if call.get("customer_id"):
            customer = await repository.find_customer_by_id(connection, tenant_id, call["customer_id"])
            if customer is not None:
                return customer["full_name"]
        return call_info.customer_name

    async def keep_permitted_tools(self, database: Database, tenant_id: UUID, agent_config: dict) -> dict:
        """
        Offer only tools this tenant may use; the same rule as for outbound calls.

        An outbound dial can be tried again later, but this caller is waiting. So when the
        permissions cannot be read in time we offer the configured tools: the tool gateway
        checks the permission again and refuses a forbidden one.
        """
        try:
            async with asyncio.timeout(PERMISSION_LOOKUP_TIMEOUT_SECONDS):
                return await keep_permitted_tools(database, tenant_id, agent_config)
        except Exception as error:  # noqa: BLE001 - no lookup problem may cost us the call
            logger.warning(
                "Tool permissions unavailable, offering the configured tools",
                extra={"tenant_id": str(tenant_id), "error_type": type(error).__name__},
            )
            return agent_config

    async def load_company_context(self, database: Database, tenant_id: UUID, call: dict) -> str | None:
        """Policies and caller memory for the prompt; None when they cannot be read in time."""
        return await load_company_context_or_none(
            database, tenant_id, call.get("customer_id"), self.settings.company_context_max_chars
        )

    # ------------------------------------------------------------------
    # transfer-destination-request
    # ------------------------------------------------------------------

    async def transfer_destination_response(
        self, connection: asyncpg.Connection, tenant_id: UUID, call: dict, is_new_webhook: bool
    ) -> dict:
        """
        New webhook  -> create/re-use the call's open transfer (+ call.transfer_requested).
        Duplicate    -> answer the same number again without writing anything.
        Same rule as for the transfer_to_human tool: tenant and agent must both allow it.
        """
        # On `connection`, not the pool: we are inside the webhook's transaction.
        decision = await ToolAuthorizer(connection).authorize(
            tenant_id, call.get("agent_config_id"), TRANSFER_TOOL_NAME
        )
        if not decision.allowed:
            logger.warning(
                "Transfer not authorized",
                extra={
                    "tenant_id": str(tenant_id),
                    "call_id": str(call["id"]),
                    "reason": decision.reason,
                },
            )
            return {"error": TRANSFER_NOT_ALLOWED_ERROR}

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
