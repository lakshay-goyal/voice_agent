"""
Campaign creation ("Business dashboard / Campaigns").

The API only RECORDS the campaign and its audience and emits
`campaign.created` - all in one transaction. It does not create call jobs:
the workflow engine consumes `campaign.created`, checks eligibility
(do-not-call, consent), creates the call jobs through the scheduling
interface and emits `campaign.launched`. This keeps the HTTP request fast and
puts the "who may we call" rules in one place.
"""

from uuid import UUID

from services.api_service.agent_configs import repository as agent_configs_repository
from services.api_service.campaigns import repository
from services.api_service.campaigns.schemas import CampaignCreate
from services.api_service.customers import repository as customers_repository
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class CampaignNotFoundError(Exception):
    """The campaign is missing or belongs to another tenant."""


class CampaignCustomerNotFoundError(Exception):
    """At least one customer id is unknown for this tenant."""


class CampaignAgentConfigNotFoundError(Exception):
    """The agent config does not belong to this tenant."""


class EmptyAudienceError(Exception):
    """The tenant has no customers to call."""


class CampaignService:
    """Create campaigns and their audience in a single transaction."""

    def __init__(self, database: Database, source_service: str):
        self.database = database
        self.source_service = source_service

    async def create_campaign(self, tenant_id: UUID, body: CampaignCreate) -> dict:
        with tracer.start_as_current_span("campaign.create") as span:
            span.set_attribute("tenant_id", str(tenant_id))
            async with self.database.transaction() as connection:
                customer_ids = await self._resolve_audience(connection, tenant_id, body)
                agent_config_id = await self._resolve_agent_config(
                    connection, tenant_id, body.agent_config_id
                )

                campaign = await repository.insert_campaign(
                    connection, tenant_id, body.name, body.reason, agent_config_id, body.start_at
                )
                await repository.insert_audience(connection, tenant_id, campaign["id"], customer_ids)

                event = DomainEvent(
                    event_type=EventType.CAMPAIGN_CREATED,
                    source_service=self.source_service,
                    tenant_id=str(tenant_id),
                    payload={
                        "campaign_id": str(campaign["id"]),
                        "name": campaign["name"],
                        "agent_config_id": str(agent_config_id) if agent_config_id else None,
                        "start_at": campaign["start_at"].isoformat(),
                        "reason": campaign["reason"],
                        "customer_ids": [str(customer_id) for customer_id in customer_ids],
                    },
                )
                await save_event_to_outbox(connection, event)
            span.set_attribute("audience_size", len(customer_ids))

        logger.info(
            "Campaign created",
            extra={
                "tenant_id": str(tenant_id),
                "campaign_id": str(campaign["id"]),
                "audience_size": len(customer_ids),
            },
        )
        return {**dict(campaign), "audience_size": len(customer_ids), "scheduled_jobs": 0}

    async def _resolve_audience(self, connection, tenant_id: UUID, body: CampaignCreate) -> list[UUID]:
        if body.all_customers:
            customer_ids = await customers_repository.list_customer_ids(connection, tenant_id)
        else:
            customer_ids = _unique_in_order(body.customer_ids)
            existing = await customers_repository.find_existing_customer_ids(
                connection, tenant_id, customer_ids
            )
            if len(existing) != len(customer_ids):
                # Unknown ids and another tenant's ids look the same to the caller.
                raise CampaignCustomerNotFoundError()

        if not customer_ids:
            raise EmptyAudienceError()
        return customer_ids

    async def _resolve_agent_config(
        self, connection, tenant_id: UUID, agent_config_id: UUID | None
    ) -> UUID | None:
        """Use the given config (if it is the tenant's) or the tenant's current default."""
        if agent_config_id is not None:
            config = await agent_configs_repository.get_agent_config(connection, tenant_id, agent_config_id)
            if config is None:
                raise CampaignAgentConfigNotFoundError()
            return config["id"]

        default_config = await agent_configs_repository.get_default_agent_config(connection, tenant_id)
        if default_config is None:
            return None  # the dispatcher will use the built-in fallback config
        return default_config["id"]


def _unique_in_order(items: list[UUID]) -> list[UUID]:
    unique_items = []
    for item in items:
        if item not in unique_items:
            unique_items.append(item)
    return unique_items


async def list_campaigns(database: Database, tenant_id: UUID, limit: int) -> list[dict]:
    rows = await repository.list_campaigns(database, tenant_id, limit)
    return [dict(row) for row in rows]


async def get_campaign(database: Database, tenant_id: UUID, campaign_id: UUID) -> dict:
    campaign = await repository.get_campaign(database, tenant_id, campaign_id)
    if campaign is None:
        raise CampaignNotFoundError()
    audience = await repository.list_audience(database, tenant_id, campaign_id)
    return {**dict(campaign), "audience": [dict(row) for row in audience]}
