"""
Tool: send an e-mail to the caller, or to the tenant's support team.

The agent chooses WHO ("customer" or "support_team"), never an address. So even an agent
that was tricked by a caller cannot mail a stranger. We only save `notification.requested`;
the notification service delivers it later, which is why the result says "queued", not "sent".

Side-effect idempotency: the event id is derived from the tool_invocation_id and the outbox
ignores an event id it already has, so running the same invocation twice sends one e-mail.
"""

import re
from uuid import UUID, uuid4, uuid5

from services.api_service.tools import repository
from services.api_service.tools.base_tool import Tool, ToolArgumentError, ToolContext, require_argument
from shared.events import DomainEvent, EventType, save_event_to_outbox

RECIPIENT_CUSTOMER = "customer"
RECIPIENT_SUPPORT_TEAM = "support_team"
AGENT_EMAIL_TEMPLATE = "agent_email"
MAX_SUBJECT_LENGTH = 200
MAX_BODY_LENGTH = 4000

# Exactly one address: a space, comma or line break could add a second recipient or mail header.
SINGLE_ADDRESS_PATTERN = re.compile(r"[^\s@,;<>]+@[^\s@,;<>]+")

NO_ADDRESS_MESSAGES = {
    RECIPIENT_CUSTOMER: "There is no e-mail address on file for this caller, so nothing was sent.",
    RECIPIENT_SUPPORT_TEAM: "This company has no support e-mail address, so nothing was sent.",
}


class SendEmailTool(Tool):
    """Queue one plain-text e-mail to an address that we already know."""

    name = "send_email"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        recipient_kind = require_argument(arguments, "to")
        if recipient_kind not in (RECIPIENT_CUSTOMER, RECIPIENT_SUPPORT_TEAM):
            raise ToolArgumentError("'to' must be 'customer' or 'support_team'")
        subject = clean_subject(str(require_argument(arguments, "subject")))
        body = str(require_argument(arguments, "body")).strip()[:MAX_BODY_LENGTH]
        if not subject or not body:
            raise ToolArgumentError("The e-mail needs a subject and a body")

        address = await self._find_address(context, recipient_kind)
        if address is None:
            return {"queued": False, "message": NO_ADDRESS_MESSAGES[recipient_kind]}

        event = build_notification_event(context, address, subject, body)
        async with context.database.transaction() as connection:
            await save_event_to_outbox(connection, event)
        return {"queued": True, "to": mask_address(address)}

    async def _find_address(self, context: ToolContext, recipient_kind: str) -> str | None:
        """The address on file, or None when there is none that we can safely use."""
        if recipient_kind == RECIPIENT_SUPPORT_TEAM:
            alert_email = await repository.get_tenant_alert_email(context.database, context.tenant_id)
            address = alert_email or context.settings.support_team_email
        elif context.customer_id is None:
            address = None
        else:
            customer = await repository.get_customer_profile(
                context.database, context.tenant_id, context.customer_id
            )
            address = customer["email"] if customer is not None else None

        address = (address or "").strip()
        return address if SINGLE_ADDRESS_PATTERN.fullmatch(address) else None


def clean_subject(raw_subject: str) -> str:
    """A line break in a subject could start a new mail header, so the subject becomes one line."""
    printable = "".join(character if character.isprintable() else " " for character in raw_subject)
    return " ".join(printable.split())[:MAX_SUBJECT_LENGTH].strip()


def mask_address(address: str) -> str:
    """alice@example.com -> a***@example.com. Enough for the caller to recognise it."""
    local_part, _, domain = address.partition("@")
    return f"{local_part[0]}***@{domain}"


def build_notification_event(context: ToolContext, address: str, subject: str, body: str) -> DomainEvent:
    """The same envelope as the gateway's tool events, so the whole call shares one correlation id."""
    return DomainEvent(
        event_id=_event_id_for(context.tool_invocation_id),
        event_type=EventType.NOTIFICATION_REQUESTED,
        source_service=context.settings.service_name,
        tenant_id=str(context.tenant_id),
        call_id=str(context.call_id) if context.call_id else None,
        tool_invocation_id=str(context.tool_invocation_id) if context.tool_invocation_id else None,
        correlation_id=context.correlation_id or str(uuid4()),
        payload={
            "channel": "email",
            "recipient": address,
            "subject": subject,
            "body": body,
            "template": AGENT_EMAIL_TEMPLATE,
        },
    )


def _event_id_for(tool_invocation_id: UUID | None) -> str:
    if tool_invocation_id is None:
        return str(uuid4())
    return str(uuid5(tool_invocation_id, EventType.NOTIFICATION_REQUESTED))
