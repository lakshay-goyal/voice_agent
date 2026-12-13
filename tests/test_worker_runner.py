"""Prove worker refusal precedes startup side effects; no Docker is needed."""

import asyncio
import os
import socket

import pytest

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from shared import worker_runner
from shared.config import Settings


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch):
    for name in (
        "APP_ENV",
        "ADMIN_API_KEY",
        "VAPI_WEBHOOK_SECRET",
        "INTERNAL_API_TOKEN",
        "COMMERCE_WEBHOOK_SECRET",
        "PAYMENT_WEBHOOK_SECRET",
        "JWT_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)


def test_insecure_worker_refuses_before_binding_or_building_tp10(monkeypatch):
    from shared.security.secret_guard import InsecureSettingsError

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    settings = Settings(
        _env_file=None,
        app_env="production",
        telemetry_enabled=False,
        database_url="postgresql://x:y@127.0.0.1:1/none",
        metrics_port=port,
    )
    monkeypatch.setattr(worker_runner, "get_settings", lambda: settings)
    workers = []

    def build_worker(database, event_bus, settings):
        workers.append(object())
        return workers[-1]

    with pytest.raises(InsecureSettingsError):
        asyncio.run(worker_runner._main(build_worker))
    assert workers == []
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", port))


def test_insecure_worker_refuses_before_tracing_tp13(monkeypatch):
    from shared.security.secret_guard import InsecureSettingsError

    settings = Settings(_env_file=None, app_env="production", telemetry_enabled=True)
    monkeypatch.setattr(worker_runner, "get_settings", lambda: settings)

    def unavailable_tracing(settings):
        raise AssertionError("Tracing must not start with insecure settings")

    monkeypatch.setattr(worker_runner, "setup_tracing", unavailable_tracing)
    with pytest.raises(InsecureSettingsError):
        asyncio.run(worker_runner._main(lambda *args: None))
