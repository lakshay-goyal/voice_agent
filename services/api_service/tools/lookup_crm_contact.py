"""Read CRM contacts during calls using trusted phone/store rows and a short outage deadline."""

import asyncio

from services.api_service.tools.base_tool import Tool, ToolContext
from shared.commerce.store_lookup import find_customer_phone, find_store_id_for_tenant
from shared.crm.base import CrmContact, CrmProvider, CrmUnavailableError
from shared.crm.factory import create_crm_provider
from shared.security.redaction import EMAIL_PATTERN, mask_pii_text
from shared.telemetry import get_logger, get_tracer

CRM_LOOKUP_DEADLINE_SECONDS = 6.0
CRM_UNAVAILABLE_MESSAGE = (
    "I can't reach the customer records right now. Continue without them, or offer a callback."
)
NOT_FOUND_RESULT = {"found": False, "contact": None}

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class CrmLookupUnavailableError(ValueError):
    """Give the gateway a safe failure message when CRM cannot answer in time."""


def mask_contact_email(email: str | None) -> str | None:
    """Only return a masked full email address; malformed contact text is withheld."""
    if email is None:
        return None
    trimmed = email.strip()
    return mask_pii_text(trimmed) if EMAIL_PATTERN.fullmatch(trimmed) else None


def build_contact_view(contact: CrmContact) -> dict:
    """Expose the live-call snapshot without the CRM id or raw email."""
    return {
        "name": contact.name,
        "email_masked": mask_contact_email(contact.email),
        "tags": list(contact.tags),
        "last_outcome": contact.last_outcome,
    }


class LookupCrmContactTool(Tool):
    """Resolve the call's own contact while keeping CRM failures safe for the agent."""

    name = "lookup_crm_contact"

    def __init__(
        self,
        crm_provider: CrmProvider | None = None,
        deadline_seconds: float = CRM_LOOKUP_DEADLINE_SECONDS,
    ):
        self._crm_provider = crm_provider
        self.deadline_seconds = deadline_seconds

    def crm_provider(self, context: ToolContext) -> CrmProvider:
        """Create the configured adapter once, hiding configuration details on failure."""
        if self._crm_provider is None:
            try:
                self._crm_provider = create_crm_provider(context.settings)
            except ValueError as error:
                self._log_unavailable(context, error)
                raise CrmLookupUnavailableError(CRM_UNAVAILABLE_MESSAGE) from None
        return self._crm_provider

    def _log_unavailable(self, context: ToolContext, error: Exception) -> None:
        logger.warning(
            "CRM lookup unavailable",
            extra={"tenant_id": str(context.tenant_id), "error_type": type(error).__name__},
        )

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        if context.customer_id is None:
            return dict(NOT_FOUND_RESULT)
        phone = await find_customer_phone(context.database, context.tenant_id, context.customer_id)
        if phone is None or not phone.strip():
            return dict(NOT_FOUND_RESULT)
        store_id = await find_store_id_for_tenant(context.database, context.tenant_id)
        if store_id is None or not store_id.strip():
            return dict(NOT_FOUND_RESULT)

        with tracer.start_as_current_span("tool.lookup_crm_contact") as span:
            span.set_attribute("tenant_id", str(context.tenant_id))
            try:
                async with asyncio.timeout(self.deadline_seconds):
                    contact = await self.crm_provider(context).find_contact(
                        context.tenant_id, store_id, phone
                    )
            except (CrmUnavailableError, TimeoutError) as error:
                # Suppress the provider exception chain before a span can record PII.
                self._log_unavailable(context, error)
                raise CrmLookupUnavailableError(CRM_UNAVAILABLE_MESSAGE) from None
            span.set_attribute("crm.found", contact is not None)
        if contact is None:
            return dict(NOT_FOUND_RESULT)
        return {"found": True, "contact": build_contact_view(contact)}
