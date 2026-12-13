"""Prove configuration edits keep versions, activation, events, and cache consistent; no Docker needed."""

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from uuid import UUID

import asyncpg
import pytest

from services.api_service.agent_configs import service
from services.api_service.agent_configs.schemas import AgentConfigUpdate
from shared.events import EventType

TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
OTHER_TENANT_ID = UUID("00000000-0000-0000-0000-000000000002")
CONFIG_ID = UUID("11111111-1111-1111-1111-111111111111")


class ConfigurationStore:
    """Keep transaction-visible state so failed edits roll back like the real database."""

    def __init__(self):
        self.config = {
            "id": CONFIG_ID,
            "tenant_id": TENANT_ID,
            "name": "Support",
            "system_prompt": "Help the customer",
            "version": 3,
            "is_default": False,
            "enabled_tools": ["get_customer_profile"],
        }
        self.events = []
        self.snapshots = []
        self.invalidated_tenants = []
        self.reject_content_update = False

    @asynccontextmanager
    async def transaction(self):
        previous_config = deepcopy(self.config)
        previous_events = list(self.events)
        previous_snapshots = list(self.snapshots)
        try:
            yield self
        except Exception:
            self.config = previous_config
            self.events = previous_events
            self.snapshots = previous_snapshots
            raise

    def invalidate(self, tenant_id):
        self.invalidated_tenants.append(tenant_id)

    async def lock(self, connection, tenant_id, config_id):
        if tenant_id != self.config["tenant_id"] or config_id != self.config["id"]:
            return None
        return dict(self.config)

    async def update(self, connection, tenant_id, config_id, values, version):
        if self.reject_content_update:
            raise asyncpg.UniqueViolationError("duplicate configuration name")
        self.config = {**values, "version": version}
        return dict(self.config)

    async def snapshot(self, connection, config, changed_fields):
        self.snapshots.append({"config": dict(config), "changed_fields": list(changed_fields)})

    async def clear_default(self, connection, tenant_id):
        self.config["is_default"] = False

    async def set_default(self, connection, tenant_id, config_id):
        self.config["is_default"] = True
        return dict(self.config)

    async def save_event(self, connection, event):
        self.events.append(event)


@pytest.fixture
def configuration_service(monkeypatch):
    store = ConfigurationStore()
    replacements = {
        "lock_agent_config": store.lock,
        "get_agent_config": store.lock,
        "update_agent_config_content": store.update,
        "insert_version_snapshot": store.snapshot,
        "clear_default_flag": store.clear_default,
        "set_default_flag": store.set_default,
    }
    for name, replacement in replacements.items():
        monkeypatch.setattr(service.repository, name, replacement)
    monkeypatch.setattr(service, "save_event_to_outbox", store.save_event)
    return service.AgentConfigService(store, store, "test-api"), store


def test_unchanged_content_keeps_current_version_and_emits_nothing(configuration_service):
    config_service, store = configuration_service
    body = AgentConfigUpdate(enabled_tools=["get_customer_profile", "get_customer_profile"])
    result = asyncio.run(config_service.update_config(TENANT_ID, CONFIG_ID, body))
    assert result["version"] == 3
    assert store.events == []
    assert store.snapshots == []
    assert store.invalidated_tenants == [TENANT_ID]


def test_content_change_and_activation_commit_as_one_edit(configuration_service):
    config_service, store = configuration_service
    result = asyncio.run(
        config_service.update_config(
            TENANT_ID, CONFIG_ID, AgentConfigUpdate(system_prompt="Answer clearly", is_default=True)
        )
    )
    assert result["version"] == 4
    assert result["system_prompt"] == "Answer clearly"
    assert result["is_default"] is True
    assert store.snapshots[0]["changed_fields"] == ["system_prompt"]
    assert [event.event_type for event in store.events] == [
        EventType.CONFIG_UPDATED,
        EventType.CONFIG_ACTIVATED,
    ]
    assert all(event.tenant_id == str(TENANT_ID) for event in store.events)
    assert store.invalidated_tenants == [TENANT_ID]


def test_clearing_default_does_not_create_a_content_version(configuration_service):
    config_service, store = configuration_service
    store.config["is_default"] = True
    result = asyncio.run(
        config_service.update_config(TENANT_ID, CONFIG_ID, AgentConfigUpdate(is_default=False))
    )
    assert result["is_default"] is False
    assert result["version"] == 3
    assert store.events == []


def test_another_tenants_configuration_is_missing_and_unchanged(configuration_service):
    config_service, store = configuration_service
    original = deepcopy(store.config)
    with pytest.raises(service.AgentConfigNotFoundError):
        asyncio.run(
            config_service.update_config(OTHER_TENANT_ID, CONFIG_ID, AgentConfigUpdate(name="Changed"))
        )
    assert store.config == original
    assert store.events == store.snapshots == store.invalidated_tenants == []


def test_duplicate_name_rolls_back_without_invalidating_cache(configuration_service):
    config_service, store = configuration_service
    store.reject_content_update = True
    original = deepcopy(store.config)
    with pytest.raises(service.DuplicateAgentConfigNameError):
        asyncio.run(config_service.update_config(TENANT_ID, CONFIG_ID, AgentConfigUpdate(name="Duplicate")))
    assert store.config == original
    assert store.events == store.snapshots == store.invalidated_tenants == []
