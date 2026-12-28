"""SQL that only get_company_context needs (always tenant scoped)."""

from uuid import UUID

from shared.database.connection import Database


async def has_email_on_this_call(database: Database, tenant_id: UUID, call_id: UUID) -> bool:
    """
    True when a send_email of this call is still running or has queued an e-mail.
    "succeeded" alone is not enough: without an address on file the tool succeeds with queued = false.
    """
    return await database.fetchval(
        """
        SELECT EXISTS (
            SELECT 1 FROM tool_invocations
            WHERE tenant_id = $1 AND call_id = $2 AND tool_name = 'send_email'
              AND (status = 'requested' OR (status = 'succeeded' AND result ->> 'queued' = 'true'))
        )
        """,
        tenant_id,
        call_id,
    )
