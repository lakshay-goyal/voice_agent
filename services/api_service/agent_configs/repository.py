"""
SQL for agent_configs and agent_config_versions (no business logic here).

Every query takes `tenant_id` and filters by it, so one tenant can never
read or change another tenant's assistant.

`connection` can be the Database or a transaction connection - both have
fetch / fetchrow / execute, so the same function works in and out of a transaction.
"""

from uuid import UUID

import asyncpg

# The fields that make up one "version" of an assistant (what we snapshot).
VERSIONED_FIELDS = [
    "name",
    "system_prompt",
    "first_message",
    "voice_id",
    "llm_model",
    "enabled_tools",
    "llm_provider",
    "voice_provider",
]


async def insert_agent_config(
    connection: asyncpg.Connection, tenant_id: UUID, values: dict
) -> asyncpg.Record:
    """New configs start at version 1 and are NOT default (activation is a separate step)."""
    return await connection.fetchrow(
        """
        INSERT INTO agent_configs (tenant_id, name, system_prompt, first_message, voice_id,
                                   llm_model, enabled_tools, is_default, version, llm_provider, voice_provider)
        VALUES ($1, $2, $3, $4, $5, $6, $7, false, 1, $8, $9)
        RETURNING *
        """,
        tenant_id,
        values["name"],
        values["system_prompt"],
        values["first_message"],
        values["voice_id"],
        values["llm_model"],
        values["enabled_tools"],
        values["llm_provider"],
        values["voice_provider"],
    )


async def update_agent_config_content(
    connection: asyncpg.Connection, tenant_id: UUID, agent_config_id: UUID, values: dict, new_version: int
) -> asyncpg.Record | None:
    return await connection.fetchrow(
        """
        UPDATE agent_configs
        SET name = $3, system_prompt = $4, first_message = $5, voice_id = $6,
            llm_model = $7, enabled_tools = $8, version = $9, updated_at = now(),
            llm_provider = $10, voice_provider = $11
        WHERE tenant_id = $1 AND id = $2
        RETURNING *
        """,
        tenant_id,
        agent_config_id,
        values["name"],
        values["system_prompt"],
        values["first_message"],
        values["voice_id"],
        values["llm_model"],
        values["enabled_tools"],
        new_version,
        values["llm_provider"],
        values["voice_provider"],
    )


async def insert_version_snapshot(
    connection: asyncpg.Connection, config_row: asyncpg.Record, changed_fields: list[str]
) -> asyncpg.Record:
    """Copy the current state of a config into the history table."""
    return await connection.fetchrow(
        """
        INSERT INTO agent_config_versions (tenant_id, agent_config_id, version, name, system_prompt,
                                           first_message, voice_id, llm_model, enabled_tools, changed_fields,
                                           llm_provider, voice_provider)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
        RETURNING *
        """,
        config_row["tenant_id"],
        config_row["id"],
        config_row["version"],
        config_row["name"],
        config_row["system_prompt"],
        config_row["first_message"],
        config_row["voice_id"],
        config_row["llm_model"],
        config_row["enabled_tools"],
        changed_fields,
        config_row["llm_provider"],
        config_row["voice_provider"],
    )


async def clear_default_flag(connection: asyncpg.Connection, tenant_id: UUID) -> None:
    """Only one config per tenant may be the default, so we reset the tenant's others first."""
    await connection.execute(
        "UPDATE agent_configs SET is_default = false, updated_at = now() WHERE tenant_id = $1 AND is_default",
        tenant_id,
    )


async def set_default_flag(
    connection: asyncpg.Connection, tenant_id: UUID, agent_config_id: UUID
) -> asyncpg.Record | None:
    return await connection.fetchrow(
        """
        UPDATE agent_configs SET is_default = true, updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        RETURNING *
        """,
        tenant_id,
        agent_config_id,
    )


async def lock_agent_config(
    connection: asyncpg.Connection, tenant_id: UUID, agent_config_id: UUID
) -> asyncpg.Record | None:
    """FOR UPDATE: two parallel edits of the same config wait for each other (no lost version)."""
    return await connection.fetchrow(
        "SELECT * FROM agent_configs WHERE tenant_id = $1 AND id = $2 FOR UPDATE",
        tenant_id,
        agent_config_id,
    )


async def get_agent_config(connection, tenant_id: UUID, agent_config_id: UUID) -> asyncpg.Record | None:
    return await connection.fetchrow(
        "SELECT * FROM agent_configs WHERE tenant_id = $1 AND id = $2",
        tenant_id,
        agent_config_id,
    )


async def get_default_agent_config(connection, tenant_id: UUID) -> asyncpg.Record | None:
    """The tenant's active assistant (used for inbound calls and when a job names no config)."""
    return await connection.fetchrow(
        "SELECT * FROM agent_configs WHERE tenant_id = $1 AND is_default LIMIT 1",
        tenant_id,
    )


async def list_agent_configs(connection, tenant_id: UUID) -> list[asyncpg.Record]:
    return await connection.fetch(
        "SELECT * FROM agent_configs WHERE tenant_id = $1 ORDER BY created_at DESC",
        tenant_id,
    )


async def list_versions(connection, tenant_id: UUID, agent_config_id: UUID) -> list[asyncpg.Record]:
    return await connection.fetch(
        """
        SELECT * FROM agent_config_versions
        WHERE tenant_id = $1 AND agent_config_id = $2
        ORDER BY version DESC
        """,
        tenant_id,
        agent_config_id,
    )
