# Notes — Spec 02 startup secret guard (T02)

Facts from `feat/workflow-alignment` @ e71dc9b.

## Settings today
- `shared/config.py:13-16` `Settings(BaseSettings)`, `env_file=".env"`, `extra="ignore"`; no environment field, no validator.
- `change-me` defaults: `admin_api_key` :34, `vapi_webhook_secret` :35, `internal_api_token` :76, `commerce_webhook_secret` :94, `payment_webhook_secret` :98, `jwt_secret` :155.
- Other credential-like defaults that are NOT `change-me`: `minio_secret_key="voiceagent-secret"` :112, `stripe_api_key="sk_test_local"` :122, `twilio_auth_token="local-twilio-token"` :126, `vapi_api_key=""` :44, `openai_api_key=""` :130, `smtp_password=""` :53.
- `get_settings()` is `@lru_cache` :168-171 (tests monkeypatch the imported name in the module under test).
- `.env.example:7,10,12,14,15,56` hold the same six `change-me` values; no `APP_ENV` line.

## Start-up paths
- Workers: `shared/worker_runner.py:92-132` `_main(build_worker)`: `get_settings()` :93, `setup_logging` :94, `setup_tracing` :95, `start_metrics_server` :96, `Database.connect` :98-99, `create_event_bus` :100, factory :102. `run_worker` :135-136 = `asyncio.run(_main(...))`.
- Every worker main uses `run_worker`: audit_writer, billing, call_dispatcher, call_lifecycle, event_telemetry, notification_service, outbox_relay, post_call_processor, scheduler (`services/scheduler/main.py:3-8`), task_queue, usage_metering, workflow_engine (grep `services/*/main.py`).
- API: `services/api_service/main.py:53-77` `lifespan` (`get_settings()` :56, `Database.connect` :58-59 first I/O); `create_app()` :80-115 (`get_settings()` :81, logging/tracing :85-86); module-level `app = create_app()` :118 (runs at import: many tests import `app`).
- Processes that start WITHOUT `run_worker` and are not the API: `services/commerce_mock/main.py:37,48,64-66`, `services/sms_gateway_mock/main.py:44,61-63`, `services/embedding_service/main.py:55,93-95`, `services/voice_simulator/main.py:33,55-56` (local twins, uvicorn), `shared/database/migrate.py` (one-off). None is in T02's ownership list (workflow.md File ownership W1).
- Compose: `docker-compose.yml:16-18` `x-python-service` uses `env_file: .env`; no `APP_ENV` set anywhere -> default `local` keeps the stack working.

## Secrets used for auth
- `shared/security/internal_auth.py:18-21` empty expected or received token -> False (fail closed), then `hmac.compare_digest`.
- `services/api_service/webhooks/routes.py:27` `verify_vapi_secret` dependency on `/webhooks/vapi`.

## Test patterns
- `tests/test_tenant_isolation.py:21-25,52-58` sets `TELEMETRY_ENABLED=false` before imports; uses `TestClient`.
- `tests/test_dashboard_api.py:16,92-98` `TestClient(app)` in-process.
- Starlette `TestClient` used as a context manager runs lifespan and re-raises a start-up exception.
- Settings can be built directly: `Settings(app_env="production", ...)` (pydantic-settings; keyword args override env).

## Contracts / decisions
- contracts.md "Secret guard (T02)": `find_insecure_secrets(settings) -> list[str]` (field names only), `ensure_secure_settings(settings)` raising `InsecureSettingsError` when `app_env != "local"`; `app_env: str = "local"`; called by `run_worker` and api start-up.
- decisions.md OPEN (P10): only `local` and `test` skip the guard; anything else (`staging`, `production`, typo) enforces. -> differs from contracts.md wording (`!= "local"`); spec follows the decisions.md default and flags it.
- CONTRACTS.md golden rule 5 (:38) workers start through `run_worker`; rule 8 (:41) never log secrets.
- `.claude/scripts/repo-checks.sh` "settings-not-environ" and `.claude/rules/python-services.md`: `os.environ/getenv` forbidden outside `shared/config.py` (guard must read `Settings` only); "no-print".
- Reviewer check: every secret compare already fails closed on empty (`shared/security/internal_auth.py:18-20`, `services/api_service/dependencies.py:65-70`, `shared/security/signatures.py:22-24`); `.env.example:55` empty `JWT_SECRET` = logins disabled.
