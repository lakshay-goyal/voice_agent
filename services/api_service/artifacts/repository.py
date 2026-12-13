"""SQL for `call_artifacts` (references only; the bytes are in Cloud Storage). Every query is tenant-scoped."""

from uuid import UUID

import asyncpg

from shared.database.connection import Database


async def call_belongs_to_tenant(database: Database, tenant_id: UUID, call_id: UUID) -> bool:
    found = await database.fetchval(
        "SELECT 1 FROM calls WHERE tenant_id = $1 AND id = $2", tenant_id, call_id
    )
    return found is not None


async def list_call_artifacts(database: Database, tenant_id: UUID, call_id: UUID) -> list[asyncpg.Record]:
    return await database.fetch(
        """
        SELECT id, call_id, kind, storage_key, content_type, size_bytes, created_at
        FROM call_artifacts
        WHERE tenant_id = $1 AND call_id = $2
        ORDER BY created_at, kind
        """,
        tenant_id,
        call_id,
    )


async def get_artifact(database: Database, tenant_id: UUID, artifact_id: UUID) -> asyncpg.Record | None:
    return await database.fetchrow(
        """
        SELECT id, call_id, kind, storage_key, content_type, size_bytes, created_at
        FROM call_artifacts
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        artifact_id,
    )
