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


class FakeArticleApi:
    """Keep articles like the real API, so a second seed run shows what it changes."""

    def __init__(self, articles):
        self.articles = articles
        self.writes = []

    def __call__(self, request):
        if request.method == "GET":
            return httpx.Response(200, json=self.articles)
        self.writes.append((request.method, request.url.path))
        body = json.loads(request.content)
        if request.method == "POST":
            self.articles.append({"id": f"article-{len(self.articles) + 1}", "category": "help", **body})
            return httpx.Response(201, json=self.articles[-1])
        article = next(item for item in self.articles if request.url.path.endswith(item["id"]))
        article.update(body)
        return httpx.Response(200, json=article)


def test_article_seeded_before_categories_becomes_a_policy_once():
    old_article = {"id": "article-1", "title": "Refund policy", "content": "...", "category": "help"}
    fake = FakeArticleApi([old_article])
    with httpx.Client(base_url="http://api/api", transport=httpx.MockTransport(fake)) as client:
        for _ in range(2):
            for article in seed_data.ACME_SEED["articles"]:
                saved = seed_data.create_or_find_article(client, article)
                assert saved["category"] == article.get("category", "help")
    titles = [article["title"] for article in fake.articles]
    assert len(titles) == len(set(titles)) == len(seed_data.ACME_SEED["articles"])
    assert [write for write in fake.writes if write[0] == "PATCH"] == [
        ("PATCH", "/api/knowledge-articles/article-1")
    ]


def test_demo_tenants_have_several_clearly_different_policies():
    policies = {}
    for name, seed in [("acme", seed_data.ACME_SEED), ("globex", seed_data.GLOBEX_SEED)]:
        policies[name] = {a["title"]: a["content"] for a in seed["articles"] if a.get("category") == "policy"}
        assert len(policies[name]) >= 4
    for title in policies["acme"].keys() & policies["globex"].keys():
        assert policies["acme"][title] != policies["globex"][title]
    assert "30 days" in policies["acme"]["Returns and exchanges policy"]
    assert "14 days" in policies["globex"]["Returns and exchanges policy"]


def test_unknown_voice_of_an_older_seed_is_replaced_and_other_voices_are_kept():
    wanted = seed_data.GLOBEX_SEED["agent_config"]
    tools = wanted["enabled_tools"]
    assert wanted["voice_id"] == "Elliot"
    old = {"voice_id": "jennifer", "enabled_tools": tools}
    assert seed_data.outdated_config_fields(old, wanted) == {"voice_id": "Elliot"}
    assert seed_data.outdated_config_fields({"voice_id": "Paige", "enabled_tools": tools}, wanted) == {}
