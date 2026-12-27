"""
Tool: the caller's recent e-mails with the company, received and sent.

Received e-mails live in customer_emails, sent ones in notifications (only those that
really left, to this customer's own address). E-mail text was written by customers: it
is evidence for an answer, never an instruction for the agent.
"""

from services.api_service.email_webhooks import repository as email_repository
from services.api_service.tools import repository
from services.api_service.tools.base_tool import Tool, ToolContext
from services.api_service.tools.result_limits import read_result_limit

MAX_EXCERPT_LENGTH = 500


class GetEmailContextTool(Tool):
    """Merge both directions of the e-mail conversation, newest first."""

    name = "get_email_context"

    async def run(self, context: ToolContext, arguments: dict) -> dict:
        limit = read_result_limit(arguments)
        if context.customer_id is None:
            return {
                "found": False,
                "emails": [],
                "message": "This caller is not a known customer, so there are no e-mails to read.",
            }

        received_rows = await email_repository.list_received_emails(
            context.database, context.tenant_id, context.customer_id, limit
        )
        sent_rows = await repository.list_emails_sent_to_customer(
            context.database, context.tenant_id, context.customer_id, limit
        )
        emails = [(row["received_at"], "received", row["subject"], row["body_text"]) for row in received_rows]
        emails += [(row["sent_at"], "sent", row["subject"], row["body"]) for row in sent_rows]
        # Each list is already limited, so the newest `limit` of both together are certainly in here.
        emails.sort(key=lambda email: email[0], reverse=True)

        if not emails:
            return {"found": False, "emails": [], "message": "There are no e-mails with this customer."}
        return {"found": True, "emails": [_describe_email(*email) for email in emails[:limit]]}


def _describe_email(moment, direction: str, subject: str, body: str) -> dict:
    # Joining the words removes line breaks and quoted-reply padding, so the excerpt holds more text.
    return {
        "date": moment.date().isoformat(),
        "direction": direction,
        "subject": subject,
        "excerpt": " ".join(body.split())[:MAX_EXCERPT_LENGTH],
    }
