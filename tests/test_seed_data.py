"""Prove repeatable upgrades of existing demo configs via the tenant API; no Docker needed."""

import json
import os

os.environ.setdefault("TELEMETRY_ENABLED", "false")

import httpx
import pytest

from scripts import seed_data
from shared.voice.tool_catalog import ALL_TOOL_NAMES


class FakeAgentConfigApi:
    """Keep API-visible config versions so seeding twice proves no duplicate update."""

    def __init__(self, update_status=200, is_default=True):
        self.config = {
            "id": "config-1",
            "name": "Agent",
            "is_default": is_default,
            "enabled_tools": list(ALL_TOOL_NAMES)[:-1],
            "version": 1,
        }
        self.versions = [dict(self.config)]
        self.update_status = update_status

    def __call__(self, request):
        if request.method == "GET":
            return httpx.Response(200, json=[self.config])
        if request.method == "PUT":
            if self.update_status != 200:
                return httpx.Response(self.update_status)
            self.config = {
                **self.config,
                **json.loads(request.content),
                "version": self.config["version"] + 1,
            }
            self.versions.append(dict(self.config))
            return httpx.Response(200, json=self.config)
        if request.url.path.endswith("/activate"):
            self.config = {**self.config, "is_default": True}
            return httpx.Response(200, json=self.config)
        raise AssertionError(f"Unexpected API request: {request.method} {request.url}")


def test_tp07_both_seed_configs_enable_catalog_tools():
    for seed in [seed_data.ACME_SEED, seed_data.GLOBEX_SEED]:
        assert seed["agent_config"]["enabled_tools"] == list(ALL_TOOL_NAMES)
        assert "lookup_crm_contact" in seed["agent_config"]["enabled_tools"]


def test_tp08_tp09_existing_config_upgraded_once():
    fake = FakeAgentConfigApi()
    body = {"name": "Agent", "enabled_tools": list(ALL_TOOL_NAMES)}
    with httpx.Client(base_url="http://api/api", transport=httpx.MockTransport(fake)) as client:
        config = seed_data.ensure_default_agent_config(client, body)
        assert config == fake.config
        assert config["enabled_tools"] == list(ALL_TOOL_NAMES)
        assert config["version"] == 2
        again = seed_data.ensure_default_agent_config(client, body)
    assert again == config
    assert [version["version"] for version in fake.versions] == [1, 2]


@pytest.mark.parametrize("status", [422, 404])
def test_tp10_rejected_seed_update_propagates(status):
    fake = FakeAgentConfigApi(update_status=status)
    with httpx.Client(base_url="http://api/api", transport=httpx.MockTransport(fake)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            seed_data.ensure_default_agent_config(
                client, {"name": "Agent", "enabled_tools": list(ALL_TOOL_NAMES)}
            )
    assert fake.config["version"] == 1


def test_tp11_missing_tools_in_seed_order():
    assert seed_data.missing_tools({"enabled_tools": ["a"]}, ["a", "b", "c"]) == ["b", "c"]
    assert seed_data.missing_tools({}, ["a", "b"]) == ["a", "b"]


def test_tp55_inactive_config_upgraded_before_activation():
    fake = FakeAgentConfigApi(is_default=False)
    with httpx.Client(base_url="http://api/api", transport=httpx.MockTransport(fake)) as client:
        config = seed_data.ensure_default_agent_config(
            client, {"name": "Agent", "enabled_tools": list(ALL_TOOL_NAMES)}
        )
    assert config["is_default"] is True
    assert config["enabled_tools"] == list(ALL_TOOL_NAMES)
    assert fake.versions[-1]["is_default"] is False
    rejected = FakeAgentConfigApi(update_status=422, is_default=False)
    with httpx.Client(base_url="http://api/api", transport=httpx.MockTransport(rejected)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            seed_data.ensure_default_agent_config(
                client, {"name": "Agent", "enabled_tools": list(ALL_TOOL_NAMES)}
            )
    assert rejected.config["is_default"] is False
