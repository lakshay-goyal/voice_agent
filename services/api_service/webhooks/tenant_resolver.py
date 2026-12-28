"""
Tenant resolver - "Verify, map tenant" in the Webhook / Event Normalizer box.

LIVE note in the diagram: "Resolve tenant from trusted number / call mapping".
We look at TRUSTED data only, in this order (docs/CONTRACTS.md):

  1. our calls row with provider_call_id == message.call.id
  2. our calls row with id == the call_id in the assistant's metadata
     (outbound: our dispatcher created the row and sent its id to the provider,
      see normalizer.read_our_call_id)
  3. inbound: the tenant line that was dialled, via tenant_phone_numbers
     (message.call.phoneNumber.number, then the phoneNumberId)

The tenant is NEVER read from a body field like metadata.tenant_id: anyone who
can send a webhook could write any tenant id there. An unknown line is rejected,
it never falls back to a "default" tenant.
"""

from dataclasses import dataclass
from uuid import UUID

from services.api_service.webhooks import repository
from services.api_service.webhooks.normalizer import ProviderCallInfo
from shared.telemetry import get_logger

logger = get_logger(__name__)

# How the tenant was found (used in logs + metrics; never contains personal data).
SOURCE_PROVIDER_CALL_ID = "provider_call_id"
SOURCE_METADATA_CALL_ID = "metadata_call_id"
SOURCE_PHONE_NUMBER = "phone_number"
SOURCE_PHONE_NUMBER_ID = "phone_number_id"


class UnknownTenantError(Exception):
    """The webhook does not belong to any tenant we know (unknown line / unknown call)."""


@dataclass
class TenantResolution:
    """The tenant of a webhook, plus our calls row if we already have one."""

    tenant_id: UUID
    source: str
    existing_call: dict | None = None


def to_uuid(value) -> UUID | None:
    """metadata.call_id comes from outside, so it may not be a valid UUID."""
    if value is None:
        return None
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def metadata_match_is_trusted(call_row_provider_id: str | None, incoming_provider_call_id: str) -> bool:
    """
    A calls row found by metadata.call_id may only be used if it is not already
    linked to a DIFFERENT provider call. Otherwise a second call could "claim"
    someone else's call row (and its tenant) just by copying the metadata.
    """
    if call_row_provider_id is None:
        return True
    return call_row_provider_id == incoming_provider_call_id


def inbound_lookup_keys(call_info: ProviderCallInfo) -> list[tuple[str, str]]:
    """
    Which tenant_phone_numbers lookups to try, in order: [(source, value), ...].
    The E.164 number is tried first because it is what the customer actually dialled.
    """
    keys = []
    if call_info.tenant_phone_number:
        keys.append((SOURCE_PHONE_NUMBER, call_info.tenant_phone_number))
    if call_info.provider_phone_number_id:
        keys.append((SOURCE_PHONE_NUMBER_ID, call_info.provider_phone_number_id))
    return keys


async def resolve_tenant(connection, call_info: ProviderCallInfo) -> TenantResolution | None:
    """Find the tenant of a webhook from trusted data. Returns None if nobody owns it."""
    # 1. A call we already know
    if call_info.provider_call_id:
        call = await repository.find_call_by_provider_id(connection, call_info.provider_call_id)
        if call is not None:
            return TenantResolution(call["tenant_id"], SOURCE_PROVIDER_CALL_ID, dict(call))

    # 2. An outbound call our dispatcher created
    our_call_id = to_uuid(call_info.our_call_id)
    if our_call_id is not None:
        call = await repository.find_call_by_id(connection, our_call_id)
        if call is not None and metadata_match_is_trusted(
            call["provider_call_id"], call_info.provider_call_id
        ):
            return TenantResolution(call["tenant_id"], SOURCE_METADATA_CALL_ID, dict(call))
        if call is not None:
            logger.warning(
                "metadata.call_id points to a call of another provider call, ignored",
                extra={"call_id": str(our_call_id)},
            )

    # 3. Inbound: the tenant line that was dialled
    for source, value in inbound_lookup_keys(call_info):
        if source == SOURCE_PHONE_NUMBER:
            tenant_id = await repository.find_tenant_by_phone_number(connection, value)
        else:
            tenant_id = await repository.find_tenant_by_provider_phone_id(connection, value)
        if tenant_id is not None:
            return TenantResolution(tenant_id, source, None)

    return None
