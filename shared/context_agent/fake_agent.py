"""A context agent without network, for tests and local experiments."""

import asyncio

from shared.context_agent.base import (
    ContextAgent,
    ContextAgentUnavailableError,
    ContextAnswer,
    ContextQuestion,
)

DEFAULT_ANSWER = ContextAnswer(answered=False, answer="The fake context agent has no answer.")


class FakeContextAgent(ContextAgent):
    """Give a prepared answer, after a delay if wanted. It honours the deadline like the real agent."""

    def __init__(
        self, answer: ContextAnswer = DEFAULT_ANSWER, delay_seconds: float = 0.0, unavailable: bool = False
    ):
        self.answer = answer
        self.delay_seconds = delay_seconds
        self.unavailable = unavailable
        self.questions: list[ContextQuestion] = []

    async def ask(self, question: ContextQuestion, deadline_seconds: float) -> ContextAnswer:
        self.questions.append(question)
        try:
            async with asyncio.timeout(deadline_seconds):
                await asyncio.sleep(self.delay_seconds)
        except TimeoutError:
            raise ContextAgentUnavailableError("The fake context agent was too slow") from None
        if self.unavailable:
            raise ContextAgentUnavailableError("The fake context agent is unavailable")
        return self.answer
