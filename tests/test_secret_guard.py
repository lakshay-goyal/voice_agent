"""Prove placeholder detection and environment policy; no Docker is needed."""

import os
from pathlib import Path

import pytest
from dotenv import dotenv_values

os.environ.setdefault("TELEMETRY_ENABLED", "false")

from shared.config import Settings

SECRET_FIELDS = (
    "admin_api_key",
    "vapi_webhook_secret",
    "internal_api_token",
    "commerce_webhook_secret",
    "payment_webhook_secret",
    "jwt_secret",
    "context_agent_secret",
    "mcp_token_secret",
    "email_webhook_secret",
)
STRONG_SECRETS = {name: f"configured-{name}" for name in SECRET_FIELDS}


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch):
    for name in ("app_env", *SECRET_FIELDS, "vapi_api_key", "smtp_password"):
        monkeypatch.delenv(name.upper(), raising=False)


def test_app_env_defaults_to_local_and_reads_environment_tp01(monkeypatch):
    assert Settings(_env_file=None).app_env == "local"
    monkeypatch.setenv("APP_ENV", "production")
    assert Settings(_env_file=None).app_env == "production"


def test_default_placeholders_are_listed_once_in_declaration_order_tp02():
    from shared.security.secret_guard import find_insecure_secrets

    assert find_insecure_secrets(Settings(_env_file=None)) == list(SECRET_FIELDS)


def test_placeholder_matching_ignores_case_and_accepts_secure_values_tp03():
    from shared.security.secret_guard import find_insecure_secrets

    values = {**STRONG_SECRETS, "jwt_secret": "Change-Me-later"}
    assert find_insecure_secrets(Settings(_env_file=None, **values)) == ["jwt_secret"]
    assert find_insecure_secrets(Settings(_env_file=None, **STRONG_SECRETS)) == []


def test_empty_optional_and_disabled_login_secrets_are_allowed_tp04():
    from shared.security.secret_guard import find_insecure_secrets

    values = {**STRONG_SECRETS, "jwt_secret": "", "vapi_api_key": ""}
    assert find_insecure_secrets(Settings(_env_file=None, **values)) == []


def test_local_and_test_environments_allow_placeholders_tp05():
    from shared.security.secret_guard import ensure_secure_settings

    for environment in ("local", "test", " Local ", "TEST"):
        assert ensure_secure_settings(Settings(_env_file=None, app_env=environment)) is None


def test_production_refusal_names_fields_without_leaking_values_tp06():
    from shared.security.secret_guard import InsecureSettingsError, ensure_secure_settings

    settings = Settings(_env_file=None, app_env="production")
    with pytest.raises(InsecureSettingsError) as error:
        ensure_secure_settings(settings)
    message = str(error.value)
    assert "production" in message
    for name in SECRET_FIELDS:
        assert name in message
        assert getattr(settings, name) not in message


def test_staging_typos_and_empty_environment_fail_closed_tp07():
    from shared.security.secret_guard import InsecureSettingsError, ensure_secure_settings

    for environment in ("staging", "prod", ""):
        with pytest.raises(InsecureSettingsError):
            ensure_secure_settings(Settings(_env_file=None, app_env=environment))


def test_production_accepts_replaced_secrets_tp08():
    from shared.security.secret_guard import ensure_secure_settings

    assert ensure_secure_settings(Settings(_env_file=None, app_env="production", **STRONG_SECRETS)) is None


def test_documented_env_file_keeps_local_startup_working_tp09():
    example = Path(__file__).resolve().parents[1] / ".env.example"
    assert "APP_ENV=local" in example.read_text().splitlines()
    assert dotenv_values(example)["APP_ENV"] == "local"

    from shared.security.secret_guard import ensure_secure_settings

    settings = Settings(_env_file=example)
    assert settings.app_env == "local"
    assert ensure_secure_settings(settings) is None


def test_optional_fields_and_embedded_repeated_markers_are_guarded_tp12():
    from shared.security.secret_guard import (
        InsecureSettingsError,
        ensure_secure_settings,
        find_insecure_secrets,
    )

    settings = Settings(
        _env_file=None,
        app_env="production",
        vapi_api_key="prefix-Change-Me-middle-change-me-tail",
        smtp_password="smtp-CHANGE-ME-private",
        **STRONG_SECRETS,
    )
    assert find_insecure_secrets(settings) == ["vapi_api_key", "smtp_password"]
    with pytest.raises(InsecureSettingsError) as error:
        ensure_secure_settings(settings)
    assert settings.vapi_api_key not in str(error.value)
    assert settings.smtp_password not in str(error.value)


def test_guard_uses_supplied_settings_after_environment_changes_tp14(monkeypatch):
    from shared.security.secret_guard import ensure_secure_settings, find_insecure_secrets

    settings = Settings(_env_file=None, app_env="production", **STRONG_SECRETS)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("JWT_SECRET", "change-me-after-construction")
    assert find_insecure_secrets(settings) == []
    assert ensure_secure_settings(settings) is None
