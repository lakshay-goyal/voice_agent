"""The default: no agent is deployed, so every question is answered from local evidence."""

from shared.context_agent.base import (
    ContextAgent,
    ContextAgentUnavailableError,
    ContextAnswer,
    ContextQuestion,
)


class DisabledContextAgent(ContextAgent):
    """Say "unavailable" at once, so the caller never waits for an agent that does not exist."""

    async def ask(self, question: ContextQuestion, deadline_seconds: float) -> ContextAnswer:
        raise ContextAgentUnavailableError("The context agent is disabled")
