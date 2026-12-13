"""Build call views after checking that the caller's tenant owns the call."""

from uuid import UUID

from services.api_service.artifacts import repository as artifacts_repository
from services.api_service.calls import repository
from shared.database.connection import Database


class CallNotFoundError(LookupError):
    """A call is missing or belongs to another tenant."""


async def list_calls(database: Database, tenant_id: UUID, status: str | None, limit: int) -> list[dict]:
    rows = await repository.list_calls(database, tenant_id, status, limit)
    return [dict(row) for row in rows]


async def get_call(database: Database, tenant_id: UUID, call_id: UUID) -> dict:
    """Collect conversation, tools, artifacts and costs only after the ownership check."""
    call = await repository.get_call_overview(database, tenant_id, call_id)
    if call is None:
        raise CallNotFoundError("Call not found")

    messages = await repository.list_call_messages(database, tenant_id, call_id)
    tool_invocations = await repository.list_tool_invocations(database, tenant_id, call_id)
    artifacts = await artifacts_repository.list_call_artifacts(database, tenant_id, call_id)
    usage_records = await repository.list_usage_records(database, tenant_id, call_id)
    return {
        **dict(call),
        "messages": [dict(row) for row in messages],
        "tool_invocations": [dict(row) for row in tool_invocations],
        "artifacts": [dict(row) for row in artifacts],
        "usage": [dict(row) for row in usage_records],
    }


async def get_call_timeline(database: Database, tenant_id: UUID, call_id: UUID) -> list[dict]:
    if await repository.get_call_by_id(database, tenant_id, call_id) is None:
        raise CallNotFoundError("Call not found")
    rows = await repository.list_audit_entries(database, tenant_id, call_id)
    return [dict(row) for row in rows]
