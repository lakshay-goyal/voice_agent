"""
ToolPermissionService - which tools a tenant may use (read + change).

The list always shows EVERY known tool. A tool without a row is shown as
allowed = false, because the gateway treats a missing row as "denied"
(fail closed).
"""

from uuid import UUID

from services.api_service.tool_permissions import repository
from services.api_service.tool_permissions.schemas import ToolPermissionChange
from shared.database.connection import Database
from shared.telemetry import get_logger
from shared.voice.assistant_builder import ALL_TOOL_NAMES

logger = get_logger(__name__)


class UnknownToolError(ValueError):
    """The request names a tool that does not exist."""


class ToolPermissionService:
    """List and change tenant tool access while rejecting unknown tool names."""

    def __init__(self, database: Database):
        self.database = database

    async def list_permissions(self, tenant_id: UUID) -> list[dict]:
        rows = await repository.list_permissions(self.database, tenant_id)
        stored_by_name = {row["tool_name"]: row for row in rows}
        permissions = []
        for tool_name in ALL_TOOL_NAMES:
            row = stored_by_name.get(tool_name)
            if row is None:
                permissions.append({"tool_name": tool_name, "allowed": False, "updated_at": None})
            else:
                permissions.append(
                    {"tool_name": tool_name, "allowed": row["allowed"], "updated_at": row["updated_at"]}
                )
        return permissions

    async def update_permissions(self, tenant_id: UUID, changes: list[ToolPermissionChange]) -> list[dict]:
        for change in changes:
            if change.tool_name not in ALL_TOOL_NAMES:
                raise UnknownToolError(f"Unknown tool '{change.tool_name}'")

        # All changes or none.
        async with self.database.transaction() as connection:
            for change in changes:
                await repository.upsert_permission(connection, tenant_id, change.tool_name, change.allowed)

        logger.info(
            "Tool permissions changed",
            extra={"tenant_id": str(tenant_id), "tool_names": [change.tool_name for change in changes]},
        )
        return await self.list_permissions(tenant_id)
