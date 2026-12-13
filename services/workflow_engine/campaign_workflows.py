"""
Campaign workflow: `campaign.created` -> one call job per audience customer.

A business creates a campaign in the dashboard ("call these 500 customers
about the summer sale, starting Monday 10:00"). The API only saves the
campaign and emits `campaign.created`; THIS handler does the heavy work:

    for every customer id in the event:
        - not a customer of this tenant      -> skipped (never trust payload ids)
        - customer is on the do-not-call list -> audience row 'skipped'
        - otherwise                           -> call job at campaign.start_at,
                                                 audience row 'scheduled'
    campaign.status = 'launched'  +  emit `campaign.launched`

Everything happens in ONE transaction (the consumer's), so a crash half way
leaves no half-launched campaign: the event is retried and starts again.
Idempotency keys "campaign:<campaign_id>:<customer_id>" make sure a retry
never creates a second job for the same customer.
"""

from uuid import UUID

import asyncpg

from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.scheduling import CallJobRequest, schedule_call_job
from shared.telemetry import get_logger, get_tracer

from services.workflow_engine import repository
from services.workflow_engine.metrics import WORKFLOW_CALL_JOBS_SCHEDULED, WORKFLOW_CAMPAIGN_CUSTOMERS_SKIPPED
from services.workflow_engine.payload_parsing import parse_uuid_list, parse_uuid_or_none
from services.workflow_engine.workflow_context import WorkflowContext

logger = get_logger(__name__)
tracer = get_tracer(__name__)

# What to do with one audience customer (see classify_campaign_customer).
DECISION_SCHEDULE = "schedule"
DECISION_SKIP_DO_NOT_CALL = "skip_do_not_call"
DECISION_SKIP_UNKNOWN_CUSTOMER = "skip_unknown_customer"


# ----------------------------------------------------------------------
# Pure helpers - unit tested in tests/test_workflow_handlers.py
# ----------------------------------------------------------------------
def build_campaign_idempotency_key(campaign_id: UUID | str, customer_id: UUID | str) -> str:
    """One campaign calls one customer at most once."""
    return f"campaign:{campaign_id}:{customer_id}"


def classify_campaign_customer(customer_found_in_tenant: bool, do_not_call: bool) -> str:
    if not customer_found_in_tenant:
        return DECISION_SKIP_UNKNOWN_CUSTOMER
    if do_not_call:
        return DECISION_SKIP_DO_NOT_CALL
    return DECISION_SCHEDULE


def campaign_can_be_launched(campaign_status: str) -> bool:
    """Only a freshly created campaign is launched; 'launched'/'completed' are left alone."""
    return campaign_status == "created"


# ----------------------------------------------------------------------
# Handler
# ----------------------------------------------------------------------
async def _choose_agent_config_id(
    connection: asyncpg.Connection, tenant_id: str, campaign_agent_config_id: UUID | None
) -> UUID | None:
    """The campaign's own config if it belongs to the tenant, else the tenant default."""
    if campaign_agent_config_id is not None:
        if await repository.agent_config_belongs_to_tenant(connection, tenant_id, campaign_agent_config_id):
            return campaign_agent_config_id
        logger.warning(
            "campaign agent config is not in this tenant, using the default", extra={"tenant_id": tenant_id}
        )
    return await repository.find_default_agent_config_id(connection, tenant_id)


async def _schedule_campaign_call(
    connection: asyncpg.Connection,
    event: DomainEvent,
    context: WorkflowContext,
    campaign_id: UUID,
    campaign: asyncpg.Record,
    agent_config_id: UUID | None,
    customer_id: UUID,
) -> asyncpg.Record:
    """Create the call job for one customer (idempotent per campaign + customer)."""
    return await schedule_call_job(
        connection,
        CallJobRequest(
            tenant_id=event.tenant_id,
            customer_id=customer_id,
            reason=campaign["reason"],
            source_service=context.source_service,
            agent_config_id=agent_config_id,
            scheduled_at=campaign["start_at"],
            campaign_id=campaign_id,
            idempotency_key=build_campaign_idempotency_key(campaign_id, customer_id),
            correlation_id=event.correlation_id,
            causation_id=event.event_id,
        ),
    )


async def schedule_campaign_customer(
    connection: asyncpg.Connection,
    event: DomainEvent,
    context: WorkflowContext,
    campaign_id: UUID,
    campaign: asyncpg.Record,
    agent_config_id: UUID | None,
    customer_id: UUID,
) -> str | None:
    """Handle ONE audience customer. Returns the new call job id, or None if the customer was skipped."""
    customer = await repository.find_customer(connection, event.tenant_id, customer_id)
    decision = classify_campaign_customer(
        customer_found_in_tenant=customer is not None,
        do_not_call=bool(customer["do_not_call"]) if customer is not None else False,
    )

    if decision == DECISION_SKIP_UNKNOWN_CUSTOMER:
        # No audience row: the id does not belong to this tenant.
        WORKFLOW_CAMPAIGN_CUSTOMERS_SKIPPED.labels(reason="unknown_customer").inc()
        return None

    if decision == DECISION_SKIP_DO_NOT_CALL:
        await repository.save_audience_member(
            connection, event.tenant_id, campaign_id, customer_id, call_job_id=None, status="skipped"
        )
        WORKFLOW_CAMPAIGN_CUSTOMERS_SKIPPED.labels(reason="do_not_call").inc()
        return None

    job = await _schedule_campaign_call(
        connection, event, context, campaign_id, campaign, agent_config_id, customer_id
    )
    await repository.save_audience_member(
        connection, event.tenant_id, campaign_id, customer_id, call_job_id=job["id"], status="scheduled"
    )
    WORKFLOW_CALL_JOBS_SCHEDULED.labels(workflow="campaign").inc()
    return str(job["id"])


async def _mark_campaign_launched(
    connection: asyncpg.Connection,
    event: DomainEvent,
    context: WorkflowContext,
    campaign_id: UUID,
    call_job_ids: list[str],
    skipped_customer_ids: list[str],
) -> None:
    """campaign.status = 'launched' + `campaign.launched` in the outbox (same transaction)."""
    await repository.mark_campaign_launched(connection, event.tenant_id, campaign_id)
    launched_event = event.create_follow_up(
        EventType.CAMPAIGN_LAUNCHED,
        {
            "campaign_id": str(campaign_id),
            "call_job_ids": call_job_ids,
            "skipped_customer_ids": skipped_customer_ids,
        },
        context.source_service,
    )
    await save_event_to_outbox(connection, launched_event)


async def handle_campaign_created(
    event: DomainEvent, connection: asyncpg.Connection, context: WorkflowContext
) -> str:
    campaign_id = parse_uuid_or_none(event.payload.get("campaign_id"))
    if campaign_id is None:
        logger.warning(
            "campaign.created without a valid campaign_id, skipping", extra={"event_id": event.event_id}
        )
        return "skipped_invalid_payload"

    # Read the campaign from OUR database (tenant filtered) instead of trusting
    # reason / start_at / agent config from the payload.
    campaign = await repository.lock_campaign(connection, event.tenant_id, campaign_id)
    if campaign is None:
        logger.warning(
            "campaign not found in this tenant, skipping",
            extra={"event_id": event.event_id, "campaign_id": str(campaign_id), "tenant_id": event.tenant_id},
        )
        return "skipped_unknown_campaign"
    if not campaign_can_be_launched(campaign["status"]):
        logger.info("campaign already launched, nothing to do", extra={"campaign_id": str(campaign_id)})
        return "skipped_already_launched"

    customer_ids, invalid_values = parse_uuid_list(event.payload.get("customer_ids"))
    agent_config_id = await _choose_agent_config_id(connection, event.tenant_id, campaign["agent_config_id"])

    call_job_ids: list[str] = []
    skipped_customer_ids: list[str] = list(invalid_values)

    with tracer.start_as_current_span("workflow.campaign.launch") as span:
        span.set_attribute("campaign.id", str(campaign_id))
        span.set_attribute("campaign.audience_size", len(customer_ids))

        for customer_id in customer_ids:
            call_job_id = await schedule_campaign_customer(
                connection, event, context, campaign_id, campaign, agent_config_id, customer_id
            )
            if call_job_id is None:
                skipped_customer_ids.append(str(customer_id))
            else:
                call_job_ids.append(call_job_id)

        await _mark_campaign_launched(
            connection, event, context, campaign_id, call_job_ids, skipped_customer_ids
        )

    logger.info(
        "campaign launched",
        extra={
            "campaign_id": str(campaign_id),
            "tenant_id": event.tenant_id,
            "call_jobs": len(call_job_ids),
            "skipped": len(skipped_customer_ids),
        },
    )
    return "campaign_launched"
