"""Build provider requests from a committed dial plan without performing I/O."""

from shared.config import Settings
from shared.voice.assistant_builder import build_assistant
from services.call_dispatcher.call_reason import find_order_id
from services.call_dispatcher.dial_models import DialPlan, NoAgentConfigError
from services.call_dispatcher.voice_providers.base import OutboundCallRequest


def build_outbound_request(
    settings: Settings, plan: DialPlan, company_context: str | None = None
) -> OutboundCallRequest:
    """Attach the tenant assistant, caller id, and the attempt's stable metadata."""
    if plan.agent_config is None:
        raise NoAgentConfigError("tenant has no agent config - create one first")

    job = plan.job
    assistant = build_assistant(
        dict(plan.agent_config),
        server_url=f"{settings.public_webhook_url}/webhooks/vapi",
        webhook_secret=settings.vapi_webhook_secret,
        customer_name=plan.customer["full_name"],
        call_reason=job["reason"],
        company_context=company_context,
    )
    extra_metadata = {}
    order_id = find_order_id(job["reason"])
    if order_id is not None:
        extra_metadata["order_id"] = order_id

    request = OutboundCallRequest(
        call_id=plan.call_id,
        dial_idempotency_key=plan.dial_idempotency_key,
        customer_phone=plan.customer["phone_number"],
        customer_name=plan.customer["full_name"],
        assistant=assistant,
        phone_number_id=plan.provider_phone_number_id,
        extra_metadata=extra_metadata,
    )

    return request
