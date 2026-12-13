"""No answer: the phone rings but nobody picks up."""

from services.voice_simulator.call_session import CallSession
from services.voice_simulator.scenarios.base import CallScenario
from services.voice_simulator.webhook_client import VapiWebhookClient


class NoAnswerScenario(CallScenario):
    """Simulate ringing without an answer and report the unsuccessful call."""

    name = "no_answer"

    async def play(self, call_session: CallSession, webhook_client: VapiWebhookClient) -> None:
        await webhook_client.send_status(call_session, "ringing")
        await self.pause()
        await self.pause()

        # Nobody spoke, so there are no messages and the duration is 0.
        await self.end_call(
            call_session,
            webhook_client,
            ended_reason="customer-did-not-answer",
            summary="The customer did not answer the call.",
            duration_seconds=0,
            has_recording=False,  # nothing was said, so nothing was recorded
        )
