"""Happy path: the customer asks a question and the knowledge base answers it."""

from services.voice_simulator.call_session import INBOUND_CALL_TYPE, CallSession
from services.voice_simulator.scenarios.base import CallScenario
from services.voice_simulator.webhook_client import VapiWebhookClient


class HappyPathScenario(CallScenario):
    """Simulate a caller receiving an answer from the knowledge base."""

    name = "happy"

    async def play(self, call_session: CallSession, webhook_client: VapiWebhookClient) -> None:
        await webhook_client.send_status(call_session, "ringing")
        await self.pause()
        call_session.add_talk_time(5)  # pretend the phone rang for 5 seconds
        await webhook_client.send_status(call_session, "in-progress")
        await self.pause()

        question = self.customer_question(call_session)
        call_session.assistant_says(call_session.first_message)
        call_session.user_says(f"Hi, I'm calling about this: {question}")
        await self.pause()

        # Inbound callers are unknown at first, so the assistant looks them up.
        if call_session.call_type == INBOUND_CALL_TYPE or not call_session.customer_name:
            call_session.add_message("tool", "get_customer_profile()")
            profile = await webhook_client.call_tool(
                call_session, self.new_tool_call_id(), "get_customer_profile", {}
            )
            name = (profile or {}).get("full_name") or (profile or {}).get("name")
            if name:
                call_session.customer_name = call_session.customer_name or name
                call_session.assistant_says(f"Thanks, I can see your account, {name}.")
            await self.pause()

        answer = await self.search_knowledge(call_session, webhook_client, question)
        call_session.assistant_says(answer, talk_seconds=8)
        await self.pause()

        call_session.user_says("Great, that answers my question. Thank you!")
        call_session.assistant_says("You're welcome! Have a great day. Goodbye!")
        await self.pause()

        await self.end_call(
            call_session,
            webhook_client,
            ended_reason="customer-ended-call",
            summary=f"The customer asked about '{question}' and the assistant answered from the knowledge base.",
        )
