"""
Business rules for agent configurations ("Agent Configuration - Prompts / tools / voice").

Rules:
  - A config belongs to exactly one tenant.
  - Every content change creates a NEW VERSION (full snapshot in
    agent_config_versions) instead of silently overwriting history.
  - Each tenant has at most one DEFAULT (active) config, used for inbound
    calls and for call jobs that name no config.
  - Each change and its event (`config.created` / `config.updated` /
    `config.activated`) are saved in ONE transaction (transactional outbox).
  - After every write we invalidate this process's config cache so the live
    path picks up the change immediately.
"""

from uuid import UUID

import asyncpg

from services.api_service.agent_configs import repository
from services.api_service.agent_configs.cache import AgentConfigCache
from services.api_service.agent_configs.schemas import AgentConfigCreate, AgentConfigUpdate
from shared.database.connection import Database
from shared.events import DomainEvent, EventType, save_event_to_outbox
from shared.telemetry import get_logger, get_tracer

logger = get_logger(__name__)
tracer = get_tracer(__name__)


class AgentConfigNotFoundError(Exception):
    """The config does not exist for THIS tenant (it may exist for another one - we do not say)."""


class DuplicateAgentConfigNameError(Exception):
    """The tenant already has a config with this name."""


class AgentConfigService:
    """Creates, versions and activates agent configs for one API process."""

    def __init__(self, database: Database, cache: AgentConfigCache, source_service: str):
        self.database = database
        self.cache = cache
        self.source_service = source_service

    async def create_config(self, tenant_id: UUID, body: AgentConfigCreate) -> dict:
        values = body.model_dump()
        values["enabled_tools"] = _unique_in_order(values["enabled_tools"])

        with tracer.start_as_current_span("agent_config.create"):
            try:
                async with self.database.transaction() as connection:
                    config = await repository.insert_agent_config(connection, tenant_id, values)
                    await repository.insert_version_snapshot(connection, config, repository.VERSIONED_FIELDS)
                    await save_event_to_outbox(
                        connection,
                        self._config_event(EventType.CONFIG_CREATED, config, repository.VERSIONED_FIELDS),
                    )
                    if body.is_default:
                        config = await self._activate_in_transaction(connection, tenant_id, config["id"])
            except asyncpg.UniqueViolationError:
                raise DuplicateAgentConfigNameError(values["name"])

        self.cache.invalidate(tenant_id)
        logger.info(
            "Agent config created", extra={"tenant_id": str(tenant_id), "agent_config_id": str(config["id"])}
        )
        return dict(config)

    async def update_config(self, tenant_id: UUID, agent_config_id: UUID, body: AgentConfigUpdate) -> dict:
        """Save the sent fields as a new version. Nothing changed -> no new version, no event."""
        requested_changes = body.model_dump(exclude_unset=True, exclude_none=True)
        wants_activation = requested_changes.pop("is_default", None)
        if "enabled_tools" in requested_changes:
            requested_changes["enabled_tools"] = _unique_in_order(requested_changes["enabled_tools"])

        with tracer.start_as_current_span("agent_config.update"):
            try:
                async with self.database.transaction() as connection:
                    config = await self._save_content_changes(
                        connection, tenant_id, agent_config_id, requested_changes
                    )
                    config = await self._apply_default_selection(
                        connection, tenant_id, config, wants_activation
                    )
            except asyncpg.UniqueViolationError:
                raise DuplicateAgentConfigNameError(requested_changes.get("name", ""))

        self.cache.invalidate(tenant_id)
        logger.info(
            "Agent config updated",
            extra={
                "tenant_id": str(tenant_id),
                "agent_config_id": str(agent_config_id),
                "version": config["version"],
            },
        )
        return dict(config)

    async def _save_content_changes(
        self, connection: asyncpg.Connection, tenant_id: UUID, agent_config_id: UUID, requested_changes: dict
    ) -> asyncpg.Record:
        """Lock the current version and save a snapshot and event only when content changes."""
        existing = await repository.lock_agent_config(connection, tenant_id, agent_config_id)
        if existing is None:
            raise AgentConfigNotFoundError(agent_config_id)

        changed_fields = find_changed_fields(dict(existing), requested_changes)
        if not changed_fields:
            return existing

        new_values = dict(existing)
        new_values.update(requested_changes)
        config = await repository.update_agent_config_content(
            connection, tenant_id, agent_config_id, new_values, existing["version"] + 1
        )
        await repository.insert_version_snapshot(connection, config, changed_fields)
        await save_event_to_outbox(
            connection, self._config_event(EventType.CONFIG_UPDATED, config, changed_fields)
        )
        return config

    async def _apply_default_selection(
        self,
        connection: asyncpg.Connection,
        tenant_id: UUID,
        config: asyncpg.Record,
        wants_activation: bool | None,
    ) -> asyncpg.Record:
        """Apply an explicit default choice inside the same transaction as the content update."""
        if wants_activation is True and not config["is_default"]:
            return await self._activate_in_transaction(connection, tenant_id, config["id"])
        if wants_activation is False and config["is_default"]:
            # Clearing the default makes inbound calls use the built-in configuration.
            await repository.clear_default_flag(connection, tenant_id)
            return await repository.get_agent_config(connection, tenant_id, config["id"])
        return config

    async def activate_config(self, tenant_id: UUID, agent_config_id: UUID) -> dict:
        """Make this config the tenant's default (the one inbound calls use)."""
        with tracer.start_as_current_span("agent_config.activate"):
            async with self.database.transaction() as connection:
                existing = await repository.lock_agent_config(connection, tenant_id, agent_config_id)
                if existing is None:
                    raise AgentConfigNotFoundError(agent_config_id)
                config = await self._activate_in_transaction(connection, tenant_id, agent_config_id)

        self.cache.invalidate(tenant_id)
        logger.info(
            "Agent config activated",
            extra={"tenant_id": str(tenant_id), "agent_config_id": str(agent_config_id)},
        )
        return dict(config)

    async def list_versions(self, tenant_id: UUID, agent_config_id: UUID) -> list[dict]:
        if await repository.get_agent_config(self.database, tenant_id, agent_config_id) is None:
            raise AgentConfigNotFoundError(agent_config_id)
        rows = await repository.list_versions(self.database, tenant_id, agent_config_id)
        return [dict(row) for row in rows]

    async def list_configs(self, tenant_id: UUID) -> list[dict]:
        """List only this tenant's configurations."""
        return [dict(row) for row in await repository.list_agent_configs(self.database, tenant_id)]

    async def get_config(self, tenant_id: UUID, agent_config_id: UUID) -> dict:
        """Keep another tenant's configuration indistinguishable from a missing one."""
        config = await repository.get_agent_config(self.database, tenant_id, agent_config_id)
        if config is None:
            raise AgentConfigNotFoundError(agent_config_id)
        return dict(config)

    async def _activate_in_transaction(
        self, connection: asyncpg.Connection, tenant_id: UUID, agent_config_id: UUID
    ) -> asyncpg.Record:
        # Order matters: first clear the old default, then set the new one,
        # otherwise the "one default per tenant" index would reject the update.
        await repository.clear_default_flag(connection, tenant_id)
        config = await repository.set_default_flag(connection, tenant_id, agent_config_id)
        event = DomainEvent(
            event_type=EventType.CONFIG_ACTIVATED,
            source_service=self.source_service,
            tenant_id=str(tenant_id),
            payload={
                "agent_config_id": str(config["id"]),
                "name": config["name"],
                "version": config["version"],
            },
        )
        await save_event_to_outbox(connection, event)
        return config

    def _config_event(
        self, event_type: str, config: asyncpg.Record, changed_fields: list[str]
    ) -> DomainEvent:
        return DomainEvent(
            event_type=event_type,
            source_service=self.source_service,
            tenant_id=str(config["tenant_id"]),
            payload={
                "agent_config_id": str(config["id"]),
                "name": config["name"],
                "version": config["version"],
                "changed_fields": changed_fields,
            },
        )


def find_changed_fields(existing: dict, requested_changes: dict) -> list[str]:
    """Names of the versioned fields whose new value differs from the stored one (stable order)."""
    changed = []
    for field_name in repository.VERSIONED_FIELDS:
        if field_name in requested_changes and requested_changes[field_name] != existing.get(field_name):
            changed.append(field_name)
    return changed


def _unique_in_order(items: list[str]) -> list[str]:
    """Drop duplicate tool names but keep the order the user gave."""
    unique_items = []
    for item in items:
        if item not in unique_items:
            unique_items.append(item)
    return unique_items
