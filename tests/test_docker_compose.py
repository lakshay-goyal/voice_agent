"""Prove revamp local-stack wiring from Compose text; no Docker needed."""

import os
from pathlib import Path

os.environ.setdefault("TELEMETRY_ENABLED", "false")

TEXT = (Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text()


def service_block(name):
    return TEXT.split(f"\n  {name}:", 1)[1].split("\n  #", 1)[0].split("\n  ", 1)[0]


def test_tp12_api_can_reach_crm():
    block = TEXT.split("\n  api:", 1)[1].split("\n  scheduler:", 1)[0]
    assert "CRM_BASE_URL: http://commerce-mock:8130" in block


def test_tp13_common_env_passes_guard_and_llm_selection():
    block = TEXT.split("environment: &common-env", 1)[1].split("  depends_on:", 1)[0]
    assert "APP_ENV: ${APP_ENV:-local}" in block
    assert "LLM_PROVIDER: ${LLM_PROVIDER:-fake}" in block


def test_tp14_scheduler_waits_for_notification_health():
    block = TEXT.split("\n  scheduler:", 1)[1].split("\n  task-queue:", 1)[0]
    assert "notification:\n        condition: service_healthy" in block


def test_context_agent_container_never_receives_the_mcp_token_secret():
    block = TEXT.split("\n  context-agent:", 1)[1].split("\n  scheduler:", 1)[0]
    assert "CONTEXT_AGENT_SECRET" in block
    assert "MCP_TOKEN_SECRET" not in block
    assert "env_file" not in block


def test_real_providers_need_an_explicit_second_compose_file():
    override = (Path(__file__).resolve().parents[1] / "docker-compose.real-providers.yml").read_text()
    assert "SMTP_HOST: mailpit" in TEXT
    assert "${SMTP_HOST:?" in override
