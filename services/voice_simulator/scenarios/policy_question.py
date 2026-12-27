"""
Policy question: the customer asks about the refund policy AND their own order.

One question that needs two sources is exactly what get_company_context is for, so this
scenario proves that path end to end, with or without a running context agent.
"""

from services.voice_simulator.call_session import CallSession
from services.voice_simulator.scenarios.base import CallScenario
from services.voice_simulator.webhook_client import VapiWebhookClient

COMPANY_CONTEXT_TOOL = "get_company_context"
MAX_SPOKEN_POLICY_CHARS = 200
NO_ANSWER_SENTENCE = "I'm sorry, I do not have that information right now. Our team will follow up with you."


def describe_company_context(result: dict | None) -> str:
    """Say the agent's answer, or build a sentence from the local evidence like a voice model would."""
    if not result or result.get("error"):
        return NO_ANSWER_SENTENCE
    if result.get("answered") and result.get("answer"):
        return str(result["answer"])

    evidence = result.get("evidence") or {}
    sentences = []
    if evidence.get("policies"):
        policy = evidence["policies"][0]
        content = " ".join(str(policy.get("content", "")).split())
        if len(content) > MAX_SPOKEN_POLICY_CHARS:
            content = content[:MAX_SPOKEN_POLICY_CHARS] + "..."
        sentences.append(f"According to our policy '{policy.get('title')}': {content}")
    if evidence.get("orders"):
        order = evidence["orders"][0]
        sentences.append(f"Your latest order {order.get('order_id')} is {order.get('status')}.")
    return " ".join(sentences) or NO_ANSWER_SENTENCE


class PolicyQuestionScenario(CallScenario):
    """Simulate a refund question answered from company policies and the caller's orders."""

    name = "policy_question"

    async def play(self, call_session: CallSession, webhook_client: VapiWebhookClient) -> None:
        await webhook_client.send_status(call_session, "ringing")
        await self.pause()
        call_session.add_talk_time(4)
        await webhook_client.send_status(call_session, "in-progress")
        await self.pause()

        order_id = call_session.metadata.get("order_id")
        order_text = f"order {order_id}" if order_id else "last order"
        question = f"What is your refund policy, and can I still return my {order_text}?"
        call_session.assistant_says(call_session.first_message)
        call_session.user_says(question)
        call_session.assistant_says("Let me check that for you, one moment.", talk_seconds=3)

        call_session.add_message("tool", f"{COMPANY_CONTEXT_TOOL}(question={question!r})")
        result = await webhook_client.call_tool(
            call_session, self.new_tool_call_id(), COMPANY_CONTEXT_TOOL, {"question": question}
        )
        call_session.assistant_says(describe_company_context(result), talk_seconds=8)
        await self.pause()

        call_session.user_says("That answers my question, thank you.")
        call_session.assistant_says("You're welcome! Goodbye!")
        await self.end_call(
            call_session,
            webhook_client,
            ended_reason="customer-ended-call",
            summary="The customer asked about the refund policy and their order; "
            "the assistant answered from the company's own data.",
        )
