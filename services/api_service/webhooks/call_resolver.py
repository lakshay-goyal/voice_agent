"""
Call resolver - gets OUR calls row for a webhook (or creates it for a new inbound call).

The tenant is already known (tenant_resolver.py). Here we:
  - link an outbound row to the provider's call id the first time we see it
  - otherwise create a new (inbound) row with the tenant, the tenant line and
    the customer matched by (tenant_id, phone), plus a call.received event
Assistant requests supply the config already selected before registration; other paths
keep the database default lookup. Existing rows keep their config.
Must run inside a transaction, because it may create a call and an event together.
"""

import asyncpg

from services.api_service.agent_configs import repository as agent_configs_repository
from services.api_service.webhooks import repository
from services.api_service.webhooks.normalizer import ProviderCallInfo
from services.api_service.webhooks.tenant_resolver import TenantResolution
from shared.events import DomainEvent, EventType, save_event_to_outbox


async def get_or_create_call(
    connection: asyncpg.Connection,
    resolution: TenantResolution,
    call_info: ProviderCallInfo,
    source_service: str,
    agent_config: dict | None = None,
) -> dict:
    tenant_id = resolution.tenant_id
    existing_call = resolution.existing_call

    if existing_call is not None:
        if existing_call["provider_call_id"] is None and call_info.provider_call_id:
            linked = await repository.set_provider_call_id(
                connection, tenant_id, existing_call["id"], call_info.provider_call_id
            )
            if linked is not None:
                return dict(linked)
        return existing_call

    return await _create_call(connection, resolution, call_info, source_service, agent_config)


async def _create_call(
    connection: asyncpg.Connection,
    resolution: TenantResolution,
    call_info: ProviderCallInfo,
    source_service: str,
    agent_config: dict | None = None,
) -> dict:
    tenant_id = resolution.tenant_id

    customer = None
    if call_info.customer_phone:
        customer = await repository.find_customer_by_phone(connection, tenant_id, call_info.customer_phone)
    customer_id = customer["id"] if customer else None

    if agent_config is None:
        default_config = await agent_configs_repository.get_default_agent_config(connection, tenant_id)
        agent_config_id = default_config["id"] if default_config else None
    else:
        agent_config_id = agent_config.get("id")

    tenant_phone_number = call_info.tenant_phone_number
    if tenant_phone_number is None and call_info.provider_phone_number_id:
        tenant_phone_number = await repository.find_phone_number_by_provider_id(
            connection, tenant_id, call_info.provider_phone_number_id
        )

    call = await repository.insert_call(
        connection,
        tenant_id=tenant_id,
        provider_call_id=call_info.provider_call_id,
        direction=call_info.direction,
        customer_id=customer_id,
        customer_phone=call_info.customer_phone,
        agent_config_id=agent_config_id,
        tenant_phone_number=tenant_phone_number,
    )
    if call is None:
        # Another webhook for the same call won the race - use its row.
        # (Its tenant came from the same trusted mapping, so we re-read it without a tenant filter.)
        return dict(await repository.find_call_by_provider_id(connection, call_info.provider_call_id))

    if call_info.direction == "inbound":
        event = DomainEvent(
            event_type=EventType.CALL_RECEIVED,
            source_service=source_service,
            tenant_id=str(tenant_id),
            call_id=str(call["id"]),
            correlation_id=str(call["id"]),
            payload={
                "provider_call_id": call_info.provider_call_id,
                "customer_phone": call_info.customer_phone,
                "customer_id": str(customer_id) if customer_id else None,
                "tenant_phone_number": tenant_phone_number,
            },
        )
        await save_event_to_outbox(connection, event)
    return dict(call)
