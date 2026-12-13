"""
Transfer: the caller wants a human, so the call is forwarded to the tenant's support desk.

Webhooks, in the order real Vapi sends them:
  status-update ringing, in-progress
  tool-calls transfer_to_human          (the agent decides a human is needed)
  transfer-destination-request          (Vapi asks the api WHERE to forward - approved number only)
  status-update forwarding              (+ destination)
  status-update ended                   (the call is over for the assistant)
  end-of-call-report endedReason=assistant-forwarded-call
"""

from services.voice_simulator.call_session import CallSession
from services.voice_simulator.scenarios.base import CallScenario
from services.voice_simulator.webhook_client import VapiWebhookClient

FORWARDED_ENDED_REASON = "assistant-forwarded-call"


class TransferScenario(CallScenario):
    """Simulate a caller being handed to the tenant's human support team."""

    name = "transfer"

    async def play(self, call_session: CallSession, webhook_client: VapiWebhookClient) -> None:
        await webhook_client.send_status(call_session, "ringing")
        await self.pause()
        call_session.add_talk_time(4)
        await webhook_client.send_status(call_session, "in-progress")
        await self.pause()

        call_session.assistant_says(call_session.first_message)
        call_session.user_says("I've tried everything already. I want to talk to a real person, please.")
        await self.pause()

        reason = "Customer asked to speak with a human agent"
        call_session.add_message("tool", f"transfer_to_human(reason={reason!r})")
        tool_result = await webhook_client.call_tool(
            call_session, self.new_tool_call_id(), "transfer_to_human", {"reason": reason}
        )
        message = (tool_result or {}).get("message") or "Let me connect you to a colleague."
        call_session.assistant_says(message)
        await self.pause()

        destination_number = await webhook_client.request_transfer_destination(call_session)
        if destination_number is None:
            # The api had no approved number: the assistant apologises and ends the call normally.
            call_session.assistant_says("I'm sorry, nobody is available right now. We will call you back.")
            await self.end_call(
                call_session,
                webhook_client,
                ended_reason="assistant-ended-call",
                summary="The customer asked for a human, but no approved transfer destination was available.",
            )
            return

        await webhook_client.send_status(
            call_session, "forwarding", {"destination": {"type": "number", "number": destination_number}}
        )
        await self.pause()

        await self.end_call(
            call_session,
            webhook_client,
            ended_reason=FORWARDED_ENDED_REASON,
            summary="The customer asked for a human and the call was forwarded to the support desk.",
        )
