"""Needs ticket: the knowledge base is not enough, so the assistant opens a support ticket."""

from services.voice_simulator.call_session import CallSession
from services.voice_simulator.scenarios.base import CallScenario
from services.voice_simulator.webhook_client import VapiWebhookClient


class NeedsTicketScenario(CallScenario):
    """Simulate an unresolved question that leads to a support ticket."""

    name = "needs_ticket"

    async def play(self, call_session: CallSession, webhook_client: VapiWebhookClient) -> None:
        await webhook_client.send_status(call_session, "ringing")
        await self.pause()
        call_session.add_talk_time(4)
        await webhook_client.send_status(call_session, "in-progress")
        await self.pause()

        problem = self.customer_question(call_session)
        call_session.assistant_says(call_session.first_message)
        call_session.user_says(f"I have a problem and I'm not happy: {problem}")
        await self.pause()

        answer = await self.search_knowledge(call_session, webhook_client, problem)
        call_session.assistant_says(answer, talk_seconds=8)
        call_session.user_says("That doesn't solve it. I need someone to look into this.")
        await self.pause()

        ticket_arguments = {
            "subject": f"Customer issue: {problem[:60]}",
            "description": f"Caller {call_session.customer_phone} reported: {problem}. Knowledge base did not resolve it.",
            "priority": "high",
        }
        call_session.add_message("tool", f"create_support_ticket(subject={ticket_arguments['subject']!r})")
        ticket = await webhook_client.call_tool(
            call_session, self.new_tool_call_id(), "create_support_ticket", ticket_arguments
        )
        ticket_id = (ticket or {}).get("ticket_id") or (ticket or {}).get("id")
        if ticket_id:
            call_session.assistant_says(
                f"I've opened a high priority ticket for you. The reference is {ticket_id}."
            )
        else:
            call_session.assistant_says("I've asked our support team to open a high priority ticket for you.")
        await self.pause()

        call_session.user_says("Okay, thank you.")
        call_session.assistant_says("Our team will contact you soon. Goodbye!")

        await self.end_call(
            call_session,
            webhook_client,
            ended_reason="assistant-ended-call",
            summary=f"The customer reported '{problem}'. It was not solved on the call, so a high priority ticket was created.",
        )
