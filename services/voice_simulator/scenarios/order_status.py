"""
Order status: the customer asks where their order is; the agent looks it up in the commerce system.

The order id comes from the call metadata (`order_id`) when the caller knows it,
otherwise a demo order id is used.
"""

from services.voice_simulator.call_session import CallSession
from services.voice_simulator.scenarios.base import CallScenario
from services.voice_simulator.webhook_client import VapiWebhookClient

DEFAULT_ORDER_ID = "ORD-1001"


def describe_order(order_result: dict | None, order_id: str) -> str:
    """Turn the lookup_order result into a sentence (the exact result shape belongs to the api)."""
    if not order_result or order_result.get("error"):
        return f"I'm sorry, I could not find order {order_id}."
    order = order_result.get("order") if isinstance(order_result.get("order"), dict) else order_result
    if order.get("found") is False:
        return f"I'm sorry, I could not find order {order_id}."
    status = order.get("status") or "being processed"
    sentence = f"Your order {order_id} is {status}."
    delivery = order.get("estimated_delivery") or order.get("expected_delivery")
    if delivery:
        sentence += f" The estimated delivery date is {delivery}."
    return sentence


class OrderStatusScenario(CallScenario):
    """Simulate an order question answered through the commerce lookup tools."""

    name = "order_status"

    async def play(self, call_session: CallSession, webhook_client: VapiWebhookClient) -> None:
        await webhook_client.send_status(call_session, "ringing")
        await self.pause()
        call_session.add_talk_time(4)
        await webhook_client.send_status(call_session, "in-progress")
        await self.pause()

        order_id = str(call_session.metadata.get("order_id") or DEFAULT_ORDER_ID)
        call_session.assistant_says(call_session.first_message)
        call_session.user_says(f"Hi, can you tell me where my order {order_id} is?")
        await self.pause()

        call_session.add_message("tool", f"lookup_order(order_id={order_id!r})")
        order_result = await webhook_client.call_tool(
            call_session, self.new_tool_call_id(), "lookup_order", {"order_id": order_id}
        )
        call_session.assistant_says(describe_order(order_result, order_id), talk_seconds=6)
        await self.pause()

        call_session.user_says("Okay, thanks for checking.")
        call_session.assistant_says("You're welcome! Have a great day. Goodbye!")
        await self.pause()

        await self.end_call(
            call_session,
            webhook_client,
            ended_reason="customer-ended-call",
            summary=f"The customer asked about the status of order {order_id}; the assistant looked it up.",
        )
