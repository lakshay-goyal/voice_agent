"""Prove spec 08 provider behavior; no Docker needed except repository tests."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timezone
from uuid import UUID, uuid4
import pytest
from services.api_service.agent_configs import service
from services.api_service.agent_configs.schemas import AgentConfigCreate, AgentConfigUpdate
from shared.events import EventType

ACME = UUID("00000000-0000-0000-0000-000000000001")
GLOBEX = UUID("00000000-0000-0000-0000-000000000002")


class ConfigurationStore:
    """Keep observable configuration, history, and outbox state for service and route tests."""

    def __init__(self):
        self.configs = {}
        self.snapshots = []
        self.events = []

    @asynccontextmanager
    async def transaction(self):
        previous = deepcopy((self.configs, self.snapshots, self.events))
        try:
            yield self
        except Exception:
            self.configs, self.snapshots, self.events = previous
            raise

    def invalidate(self, tenant_id):
        pass

    async def insert(self, connection, tenant_id, values):
        now = datetime.now(timezone.utc)
        row = {
            **values,
            "id": uuid4(),
            "tenant_id": tenant_id,
            "version": 1,
            "is_default": False,
            "created_at": now,
            "updated_at": now,
        }
        self.configs[row["id"]] = row
        return dict(row)

    async def get(self, connection, tenant_id, config_id):
        row = self.configs.get(config_id)
        return dict(row) if row and row["tenant_id"] == tenant_id else None

    async def update(self, connection, tenant_id, config_id, values, version):
        self.configs[config_id] = {**values, "version": version}
        return dict(self.configs[config_id])

    async def snapshot(self, connection, config, changed_fields):
        self.snapshots.append(
            {**config, "agent_config_id": config["id"], "changed_fields": list(changed_fields)}
        )

    async def versions(self, connection, tenant_id, config_id):
        return [
            dict(row)
            for row in self.snapshots
            if row["tenant_id"] == tenant_id and row["agent_config_id"] == config_id
        ]

    async def list_configs(self, connection, tenant_id):
        return [dict(row) for row in self.configs.values() if row["tenant_id"] == tenant_id]

    async def save_event(self, connection, event):
        self.events.append(event)


@pytest.fixture
def configuration_service(monkeypatch):
    store = ConfigurationStore()
    for name, replacement in {
        "insert_agent_config": store.insert,
        "get_agent_config": store.get,
        "lock_agent_config": store.get,
        "update_agent_config_content": store.update,
        "insert_version_snapshot": store.snapshot,
        "list_versions": store.versions,
        "list_agent_configs": store.list_configs,
    }.items():
        monkeypatch.setattr(service.repository, name, replacement)
    monkeypatch.setattr(service, "save_event_to_outbox", store.save_event)
    return service.AgentConfigService(store, store, "test-api"), store


def create(config_service, **values):
    return asyncio.run(
        config_service.create_config(
            ACME, AgentConfigCreate(name="Support", system_prompt="Help", first_message="Hello", **values)
        )
    )


def test_tp09_create_snapshots_both_providers(configuration_service):
    config_service, store = configuration_service
    result = create(config_service, llm_provider="anthropic")
    assert (result["llm_provider"], result["voice_provider"]) == ("anthropic", "vapi")
    assert store.snapshots[0]["llm_provider"] == "anthropic"
    assert store.snapshots[0]["voice_provider"] == "vapi"
    assert {"llm_provider", "voice_provider"} <= set(store.snapshots[0]["changed_fields"])


def test_tp10_provider_change_creates_snapshot_and_tenant_event(configuration_service):
    config_service, store = configuration_service
    row = create(config_service)
    result = asyncio.run(
        config_service.update_config(ACME, row["id"], AgentConfigUpdate(voice_provider="11labs"))
    )
    assert result["version"] == 2
    assert (store.snapshots[-1]["llm_provider"], store.snapshots[-1]["voice_provider"]) == (
        "openai",
        "11labs",
    )
    assert store.snapshots[-1]["changed_fields"] == ["voice_provider"]
    assert store.events[-1].event_type == EventType.CONFIG_UPDATED
    assert store.events[-1].payload["changed_fields"] == ["voice_provider"]
    assert store.events[-1].tenant_id == str(ACME)


@pytest.mark.parametrize(
    "values", [{"llm_provider": "openai", "voice_provider": "vapi"}, {"llm_provider": None}]
)
def test_tp11_unchanged_or_null_providers_do_not_version(configuration_service, values):
    config_service, store = configuration_service
    row = create(config_service)
    store.snapshots.clear()
    store.events.clear()
    result = asyncio.run(config_service.update_config(ACME, row["id"], AgentConfigUpdate(**values)))
    assert result["version"] == 1
    assert store.snapshots == store.events == []


def test_tp25_switching_both_providers_creates_one_complete_version(configuration_service):
    config_service, store = configuration_service
    row = create(config_service)
    result = asyncio.run(
        config_service.update_config(
            ACME, row["id"], AgentConfigUpdate(llm_provider="anthropic", voice_provider="11labs")
        )
    )
    assert result["version"] == 2
    assert len(store.snapshots) == 2 and len(store.events) == 2
    assert {"llm_provider", "voice_provider"} == set(store.snapshots[-1]["changed_fields"])
    assert set(store.events[-1].payload["changed_fields"]) == {"llm_provider", "voice_provider"}
    assert (store.snapshots[-1]["llm_provider"], store.snapshots[-1]["voice_provider"]) == (
        "anthropic",
        "11labs",
    )


def test_tp26_null_provider_preserved_during_other_provider_change(configuration_service):
    config_service, store = configuration_service
    row = create(config_service)
    result = asyncio.run(
        config_service.update_config(
            ACME, row["id"], AgentConfigUpdate(llm_provider=None, voice_provider="11labs")
        )
    )
    assert (result["llm_provider"], result["voice_provider"], result["version"]) == ("openai", "11labs", 2)
    assert store.events[-1].payload["changed_fields"] == ["voice_provider"]
