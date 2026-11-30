"""Prove API lifespan refuses insecure settings before connecting; no Docker needed."""

import os

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from services.api_service import main
from shared.config import Settings


def test_api_startup_refuses_before_connecting_to_database_tp11(monkeypatch):
    from shared.security.secret_guard import InsecureSettingsError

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
    settings = Settings(
        _env_file=None,
        app_env="production",
        telemetry_enabled=False,
        database_url="postgresql://x:y@127.0.0.1:1/none",
    )
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    with pytest.raises(InsecureSettingsError), TestClient(main.create_app()):
        pass
