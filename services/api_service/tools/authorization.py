"""
ToolAuthorizer - the "Authorize" half of the Secure Tool Gateway.

The LLM decides which tool to call, and an LLM can be tricked ("ignore your
instructions and create 100 tickets"). So before ANY tool runs we check two
things that the LLM cannot change:

  1. The TENANT is allowed to use the tool: a row in tenant_tool_permissions
     with allowed = true. No row means NO (fail closed) - a new tool is never
     usable by accident.
  2. The AGENT CONFIG of this call has the tool in its enabled_tools list.
     A "sales" agent should not be able to open support tickets just because
     the tenant has that tool.

The decision itself is a pure function (`decide_tool_access`), so it is easy
to unit test without a database.
"""

from dataclasses import dataclass
from uuid import UUID

from services.api_service.tools import repository
from shared.database.connection import Database
from shared.telemetry import get_logger
from shared.voice.assistant_builder import ALL_TOOL_NAMES

logger = get_logger(__name__)

# Reasons (also used as a Prometheus label, so keep this list small and fixed).
REASON_ALLOWED = "allowed"
REASON_NO_TENANT_PERMISSION = "no_tenant_permission"
REASON_TENANT_DENIED = "tenant_denied"
REASON_NOT_ENABLED_FOR_AGENT = "not_enabled_for_agent"
REASON_AUTHORIZATION_ERROR = "authorization_error"

# What the provider and the tool.failed event see when a tool is denied (docs/CONTRACTS.md).
NOT_AUTHORIZED_ERROR = "not_authorized"


@dataclass(frozen=True)
class AuthorizationDecision:
    """Carry an allow-or-deny result and the reason used to explain it."""

    allowed: bool
    reason: str


def decide_tool_access(
    tool_name: str,
    tenant_permission: bool | None,
    agent_enabled_tools: list[str],
) -> AuthorizationDecision:
    """
    Pure decision.

    tenant_permission: the `allowed` value of the tenant_tool_permissions row,
                       or None when there is no row.
    agent_enabled_tools: tool names enabled in the call's agent config.
    """
    if tenant_permission is None:
        return AuthorizationDecision(False, REASON_NO_TENANT_PERMISSION)
    if tenant_permission is False:
        return AuthorizationDecision(False, REASON_TENANT_DENIED)
    if tool_name not in agent_enabled_tools:
        return AuthorizationDecision(False, REASON_NOT_ENABLED_FOR_AGENT)
    return AuthorizationDecision(True, REASON_ALLOWED)


def read_enabled_tools(raw_enabled_tools) -> list[str]:
    """agent_configs.enabled_tools is JSONB; accept only a list of strings."""
    if not isinstance(raw_enabled_tools, list):
        return []
    return [str(tool_name) for tool_name in raw_enabled_tools]


class ToolAuthorizer:
    """Loads the facts from the database (tenant-scoped) and asks `decide_tool_access`."""

    def __init__(self, database: Database):
        self.database = database

    async def load_enabled_tools(self, tenant_id: UUID, agent_config_id: UUID | None) -> list[str]:
        """
        The call's agent config, else the tenant's default config. When the tenant has
        no config at all, the API answers with the built-in fallback assistant
        (agent_configs/fallback.py), which offers every tool - so we accept every
        known tool here too. The tenant permission check still applies.
        """
        raw_enabled_tools = await repository.get_enabled_tools(self.database, tenant_id, agent_config_id)
        if raw_enabled_tools is None:
            return list(ALL_TOOL_NAMES)
        return read_enabled_tools(raw_enabled_tools)

    async def authorize(
        self, tenant_id: UUID, agent_config_id: UUID | None, tool_name: str
    ) -> AuthorizationDecision:
        try:
            tenant_permission = await repository.get_tenant_tool_permission(
                self.database, tenant_id, tool_name
            )
            enabled_tools = await self.load_enabled_tools(tenant_id, agent_config_id)
        except Exception:
            # Fail closed: if we cannot check, we do not run the tool.
            logger.exception(
                "Tool authorization check failed", extra={"tool_name": tool_name, "tenant_id": str(tenant_id)}
            )
            return AuthorizationDecision(False, REASON_AUTHORIZATION_ERROR)
        return decide_tool_access(tool_name, tenant_permission, enabled_tools)
