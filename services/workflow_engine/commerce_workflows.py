"""
Commerce workflows: commerce events -> proactive calls or SMS.

Diagram SCHEDULING note: "Event Processing turns commerce events into call
jobs via the application scheduling interface". That interface is
`shared/scheduling/call_scheduler.py::schedule_call_job`; we never INSERT
into call_jobs ourselves.

    commerce.order_delayed     -> call job "Order <id> delayed - proactive update call"
    commerce.refund_requested  -> call job "Refund request for order <id> - confirm details"
    commerce.order_shipped     -> notification.requested (SMS), no call

The word "order" in the reason makes the voice simulator pick its
`order_status` scenario, so the demo call talks about the order.

Idempotency: the call job key is "commerce:<event_id>". Even if the same
event is handled twice (e.g. after a dead-letter replay), only one job exists.
"""

import asyncpg

from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.scheduling import CallJobRequest, schedule_call_job
from shared.telemetry import get_logger, get_tracer

from services.workflow_engine import repository
from services.workflow_engine.metrics import WORKFLOW_CALL_JOBS_SCHEDULED, WORKFLOW_NOTIFICATIONS_REQUESTED
from services.workflow_engine.payload_parsing import parse_uuid_or_none
from services.workflow_engine.workflow_context import WorkflowContext

logger = get_logger(__name__)
tracer = get_tracer(__name__)


# ----------------------------------------------------------------------
# Pure helpers (no database) - unit tested in tests/test_workflow_handlers.py
# ----------------------------------------------------------------------
def build_order_delayed_reason(order_id: str) -> str:
    return f"Order {order_id} delayed - proactive update call"


def build_refund_requested_reason(order_id: str) -> str:
    return f"Refund request for order {order_id} - confirm details"


def build_commerce_idempotency_key(event_id: str) -> str:
    """One commerce event can create at most one call job."""
    return f"commerce:{event_id}"


def build_order_shipped_sms(customer_name: str | None, order_id: str) -> dict:
    """The notification.requested payload for an 'order shipped' SMS."""
    greeting = f"Hi {customer_name}" if customer_name else "Hi"
    return {
        "channel": "sms",
        "subject": f"Order {order_id} shipped",
        "body": f"{greeting}, good news: your order {order_id} has shipped and is on its way.",
        "template": "order_shipped_sms",
    }


# ----------------------------------------------------------------------
# Handlers (signature: event, connection, context -> outcome text)
# ----------------------------------------------------------------------
async def _find_known_customer(event: DomainEvent, connection: asyncpg.Connection) -> asyncpg.Record | None:
    """
    The customer the commerce event is about, or None.

    The API sets customer_id only when it matched the phone number to a
    customer of THIS tenant; we still re-check the tenant here because a
    handler must never trust ids inside a payload on their own.
    """
    customer_id = parse_uuid_or_none(event.payload.get("customer_id"))
    if customer_id is None:
        logger.info(
            "commerce event for an unknown customer, skipping",
            extra={"event_id": event.event_id, "event_type": event.event_type, "tenant_id": event.tenant_id},
        )
        return None

    customer = await repository.find_customer(connection, event.tenant_id, customer_id)
    if customer is None:
        logger.warning(
            "commerce event names a customer that is not in this tenant, skipping",
            extra={"event_id": event.event_id, "tenant_id": event.tenant_id},
        )
    return customer


async def _schedule_commerce_call(
    event: DomainEvent, connection: asyncpg.Connection, context: WorkflowContext, reason: str
) -> str:
    customer = await _find_known_customer(event, connection)
    if customer is None:
        return "skipped_unknown_customer"

    with tracer.start_as_current_span("workflow.commerce.schedule_call") as span:
        span.set_attribute("event.type", event.event_type)
        agent_config_id = await repository.find_default_agent_config_id(connection, event.tenant_id)
        job = await schedule_call_job(
            connection,
            CallJobRequest(
                tenant_id=event.tenant_id,
                customer_id=customer["id"],
                reason=reason,
                source_service=context.source_service,
                agent_config_id=agent_config_id,
                scheduled_at=None,  # as soon as possible (dispatcher still checks calling hours)
                idempotency_key=build_commerce_idempotency_key(event.event_id),
                correlation_id=event.correlation_id,
                causation_id=event.event_id,
            ),
        )
        span.set_attribute("call_job.id", str(job["id"]))

    WORKFLOW_CALL_JOBS_SCHEDULED.labels(workflow="commerce").inc()
    logger.info(
        "commerce event turned into a call job",
        extra={
            "event_id": event.event_id,
            "event_type": event.event_type,
            "call_job_id": str(job["id"]),
            "tenant_id": event.tenant_id,
        },
    )
    return "call_job_scheduled"


async def handle_order_delayed(
    event: DomainEvent, connection: asyncpg.Connection, context: WorkflowContext
) -> str:
    order_id = str(event.payload.get("order_id", "unknown"))
    return await _schedule_commerce_call(event, connection, context, build_order_delayed_reason(order_id))


async def handle_refund_requested(
    event: DomainEvent, connection: asyncpg.Connection, context: WorkflowContext
) -> str:
    order_id = str(event.payload.get("order_id", "unknown"))
    return await _schedule_commerce_call(event, connection, context, build_refund_requested_reason(order_id))


async def handle_order_shipped(
    event: DomainEvent, connection: asyncpg.Connection, context: WorkflowContext
) -> str:
    """A shipped order is good news: a short SMS is enough, no call needed."""
    customer = await _find_known_customer(event, connection)
    if customer is None:
        return "skipped_unknown_customer"

    order_id = str(event.payload.get("order_id", "unknown"))
    notification_payload = build_order_shipped_sms(customer["full_name"], order_id)
    # The phone number comes from OUR customer row (trusted), not the webhook body.
    notification_payload["recipient"] = customer["phone_number"]

    notification_event = event.create_follow_up(
        EventType.NOTIFICATION_REQUESTED, notification_payload, context.source_service
    )
    await save_event_to_outbox(connection, notification_event)

    WORKFLOW_NOTIFICATIONS_REQUESTED.labels(channel="sms").inc()
    logger.info(
        "order shipped SMS requested",
        extra={"event_id": event.event_id, "customer_id": str(customer["id"]), "tenant_id": event.tenant_id},
    )
    return "notification_requested"
