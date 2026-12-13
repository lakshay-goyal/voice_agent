"""Validate tenant references and schedule calls with their outbox event."""

from uuid import UUID

from services.api_service.agent_configs import repository as agent_configs_repository
from services.api_service.call_jobs import repository
from services.api_service.call_jobs.schemas import CallJobCreate
from services.api_service.customers import repository as customers_repository
from shared.database.connection import Database
from shared.scheduling import CallJobRequest, schedule_call_job


class CallJobCustomerNotFoundError(Exception):
    """The requested customer is missing or belongs to another tenant."""


class CallJobAgentConfigNotFoundError(Exception):
    """The requested agent config is missing or belongs to another tenant."""


async def create_call_job(
    database: Database, tenant_id: UUID, body: CallJobCreate, source_service: str
) -> dict:
    # Validate references before starting the scheduling transaction, as before.
    if await customers_repository.get_tenant_customer(database, tenant_id, body.customer_id) is None:
        raise CallJobCustomerNotFoundError()
    if body.agent_config_id is not None:
        config = await agent_configs_repository.get_agent_config(database, tenant_id, body.agent_config_id)
        if config is None:
            raise CallJobAgentConfigNotFoundError()

    request = CallJobRequest(
        tenant_id=str(tenant_id),
        customer_id=body.customer_id,
        agent_config_id=body.agent_config_id,
        reason=body.reason,
        scheduled_at=body.scheduled_at,
        idempotency_key=body.idempotency_key,
        source_service=source_service,
    )
    async with database.transaction() as connection:
        job = await schedule_call_job(connection, request)
    return dict(job)


async def list_call_jobs(
    database: Database, tenant_id: UUID, status: str | None, limit: int, campaign_id: UUID | None
) -> list[dict]:
    rows = await repository.list_call_jobs(database, tenant_id, status, limit, campaign_id)
    return [dict(row) for row in rows]


# Keep the shared scheduling interface available to existing importers.
__all__ = ["CallJobRequest", "schedule_call_job", "create_call_job", "list_call_jobs"]
