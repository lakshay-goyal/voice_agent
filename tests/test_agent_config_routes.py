"""Prove spec 08 provider behavior; no Docker needed except repository tests."""

import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from copy import deepcopy
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from services.api_service.agent_configs.routes import router, get_agent_config_service
from services.api_service.dependencies import TenantContext, require_tenant
from tests.test_agent_config_service import ACME, GLOBEX, configuration_service, create

assert configuration_service  # Imported fixture reused by this module.


@pytest.fixture
def route_client(configuration_service):
    config_service, store = configuration_service
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_agent_config_service] = lambda: config_service
    app.dependency_overrides[require_tenant] = lambda: TenantContext(ACME)
    with TestClient(app) as client:
        yield client, app, config_service, store


def test_tp13_bad_create_provider_is_rejected_without_writes(route_client):
    client, _, _, store = route_client
    result = client.post(
        "/api/agent-configs",
        json={"name": "A", "system_prompt": "Help", "first_message": "Hello", "llm_provider": "gpt"},
    )
    assert result.status_code == 422
    assert "llm_provider" in str(result.json()["detail"])
    assert store.configs == {}
    assert store.events == store.snapshots == []


def test_tp14_bad_update_provider_preserves_config_and_history(route_client):
    client, _, config_service, store = route_client
    row = create(config_service)
    before = deepcopy((store.configs, store.snapshots, store.events))
    result = client.put(f"/api/agent-configs/{row['id']}", json={"voice_provider": "robot"})
    assert result.status_code == 422
    assert "voice_provider" in str(result.json()["detail"])
    assert (store.configs, store.snapshots, store.events) == before


def test_tp15_provider_update_is_returned_as_new_version(route_client):
    client, _, config_service, _ = route_client
    row = create(config_service)
    result = client.put(f"/api/agent-configs/{row['id']}", json={"llm_provider": "anthropic"})
    assert result.status_code == 200
    assert result.json()["llm_provider"] == "anthropic"
    assert result.json()["version"] == 2


def test_tp16_other_tenant_cannot_read_edit_or_list_versions(route_client):
    client, app, config_service, store = route_client
    row = create(config_service)
    before = deepcopy((store.configs, store.snapshots, store.events))
    app.dependency_overrides[require_tenant] = lambda: TenantContext(GLOBEX)
    path = f"/api/agent-configs/{row['id']}"
    assert client.get(path).status_code == 404
    assert client.put(path, json={"llm_provider": "anthropic"}).status_code == 404
    assert client.get(path + "/versions").status_code == 404
    assert (store.configs, store.snapshots, store.events) == before


def test_tp17_old_versions_return_null_providers(route_client):
    client, _, config_service, store = route_client
    row = create(config_service)
    store.snapshots[0].update(llm_provider=None, voice_provider=None)
    client.put(f"/api/agent-configs/{row['id']}", json={"llm_provider": "anthropic"})
    result = client.get(f"/api/agent-configs/{row['id']}/versions")
    assert result.status_code == 200
    old, new = result.json()
    assert old["llm_provider"] is None and old["voice_provider"] is None
    assert (new["llm_provider"], new["voice_provider"]) == ("anthropic", "vapi")


def test_tp23_create_and_read_expose_selected_providers(route_client):
    client, _, _, store = route_client
    result = client.post(
        "/api/agent-configs",
        json={"name": "A", "system_prompt": "Help", "first_message": "Hello", "llm_provider": "anthropic"},
    )
    assert result.status_code == 201
    row = result.json()
    for body in [
        row,
        client.get(f"/api/agent-configs/{row['id']}").json(),
        client.get("/api/agent-configs").json()[0],
    ]:
        assert (body["llm_provider"], body["voice_provider"]) == ("anthropic", "vapi")
    assert {"llm_provider", "voice_provider"} <= set(store.events[0].payload["changed_fields"])


def test_tp24_viewer_cannot_write_providers(route_client):
    client, app, config_service, store = route_client
    row = create(config_service)
    before = deepcopy((store.configs, store.snapshots, store.events))
    app.dependency_overrides[require_tenant] = lambda: TenantContext(ACME, role="viewer")
    body = {"name": "A", "system_prompt": "Help", "first_message": "Hello", "llm_provider": "anthropic"}
    assert client.post("/api/agent-configs", json=body).status_code == 403
    assert client.put(f"/api/agent-configs/{row['id']}", json=body).status_code == 403
    assert (store.configs, store.snapshots, store.events) == before
