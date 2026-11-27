"""
The workflow DISPATCH TABLE: which handler runs for which event type.

It is a plain dictionary on purpose. To add a workflow:
    1. write `async def handle_x(event, connection, context) -> str` in a feature file
    2. add one line here
    3. add the event type to docs/CONTRACTS.md "Who consumes what"

The consumer subscribes to exactly the keys of this dictionary, so the table
is also the single list of events the workflow engine cares about.
Every handler returns a short "outcome" text that is used as a metric label.
"""

from typing import Awaitable, Callable

import asyncpg

from shared.events import DomainEvent, EventType

from services.workflow_engine.billing_workflows import handle_payment_failed
from services.workflow_engine.campaign_workflows import handle_campaign_created
from services.workflow_engine.commerce_workflows import (
    handle_order_delayed,
    handle_order_shipped,
    handle_refund_requested,
)
from services.workflow_engine.redial_workflows import handle_call_finalized
from services.workflow_engine.workflow_context import WorkflowContext

WorkflowHandler = Callable[[DomainEvent, asyncpg.Connection, WorkflowContext], Awaitable[str]]

WORKFLOW_HANDLERS: dict[str, WorkflowHandler] = {
    EventType.COMMERCE_ORDER_DELAYED: handle_order_delayed,         # -> proactive call
    EventType.COMMERCE_REFUND_REQUESTED: handle_refund_requested,   # -> confirmation call
    EventType.COMMERCE_ORDER_SHIPPED: handle_order_shipped,         # -> SMS only
    EventType.CAMPAIGN_CREATED: handle_campaign_created,            # -> many calls + campaign.launched
    EventType.PAYMENT_FAILED: handle_payment_failed,                # -> billing e-mail
    EventType.CALL_FINALIZED: handle_call_finalized,                # -> no-answer redial (maybe)
}


def find_handler(event_type: str) -> WorkflowHandler | None:
    return WORKFLOW_HANDLERS.get(event_type)
