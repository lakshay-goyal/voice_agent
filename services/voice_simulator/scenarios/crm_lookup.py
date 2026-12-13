"""Read a CRM contact through the live gateway and include a unique mail-search reference."""

from services.voice_simulator.call_session import CallSession
from services.voice_simulator.scenarios.base import CallScenario
from services.voice_simulator.webhook_client import VapiWebhookClient

CRM_LOOKUP_TOOL = "lookup_crm_contact"


def describe_crm_contact(result: dict | None) -> str:
    """Turn the gateway's fixed CRM result into the assistant's spoken sentence."""
    if result is None or "error" in result:
        return "I'm sorry, I could not reach our customer records right now."
    if result.get("found") is not True:
        return "I could not find you in our customer records."
    contact = result.get("contact") or {}
    name = contact.get("name") or "there"
    sentence = f"Thanks, {name}. I can see your account."
    if contact.get("last_outcome"):
        sentence += f" Your last call was marked {contact['last_outcome']}."
    return sentence


class CrmLookupScenario(CallScenario):
    """Exercise the same contact read and final report that a real caller would use."""

    name = "crm_lookup"

    async def play(self, call_session: CallSession, webhook_client: VapiWebhookClient) -> None:
        await webhook_client.send_status(call_session, "ringing")
        await self.pause()
        call_session.add_talk_time(4)
        await webhook_client.send_status(call_session, "in-progress")
        await self.pause()
        call_session.assistant_says(call_session.first_message)
        call_session.user_says("What do you have on file for me?")
        call_session.add_message("tool", f"{CRM_LOOKUP_TOOL}()")
        result = await webhook_client.call_tool(call_session, self.new_tool_call_id(), CRM_LOOKUP_TOOL, {})
        call_session.assistant_says(describe_crm_contact(result))
        await self.pause()
        call_session.user_says("Thanks for checking.")
        call_session.assistant_says("You're welcome. Goodbye!")
        await self.end_call(
            call_session,
            webhook_client,
            ended_reason="customer-ended-call",
            summary="The customer asked what we have on file; the assistant read the CRM contact. "
            f"Reference {call_session.provider_call_id}.",
        )
