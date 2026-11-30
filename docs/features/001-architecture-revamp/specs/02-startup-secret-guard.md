# Spec 02 — Startup secret guard

Feature: 001-architecture-revamp · Task: T02 · Tier: deep · P: P10 · Depends: —

## Problem
Six secrets still default to `change-me-*` (`shared/config.py:34,35,76,94,98,155`) and nothing stops a service from
starting with them: `shared/worker_runner.py:92-102` and `services/api_service/main.py:53-60` go straight from
`get_settings()` to opening the database (finding F3, "no refuse-to-start check outside dev"). When this task is done,
`Settings` has an `app_env` field, and outside `local` / `test` every worker started by `run_worker` and the API refuse
to start while any setting still holds a `change-me` placeholder, naming the fields but never their values. The local
compose stack keeps working unchanged because `app_env` defaults to `local`.

## Requirements
- **R1** (P10) The `Settings` class shall expose `app_env: str = "local"`, filled from the `APP_ENV` environment variable.
- **R2** (P10) When `find_insecure_secrets(settings)` is called, the secret guard shall return, in `Settings` field
  declaration order and each name once, the name of every `str` field whose value contains `change-me`
  (case-insensitive); empty values are not reported.
- **R3** (P10) While `app_env`, trimmed and lower-cased, is `local` or `test`, `ensure_secure_settings(settings)` shall
  return `None` whatever the secrets are.
- **R4** (P10) If `app_env` is any other value (including empty, `staging`, `production` or a typo) and
  `find_insecure_secrets` returns at least one name, then `ensure_secure_settings` shall raise `InsecureSettingsError`
  whose message contains the `app_env` value and every returned field name, and contains no value of any returned field
  (the `app_env` value is the only value shown).
- **R5** (P10) If `app_env` is not `local` / `test` and `find_insecure_secrets` returns an empty list, then
  `ensure_secure_settings` shall return `None`.
- **R6** (P10) When a worker starts through `run_worker`, the worker runner shall call `ensure_secure_settings` right
  after `setup_logging` and before tracing, the metrics server, the database, the event bus and the worker factory, so
  an `InsecureSettingsError` ends the process (non-zero exit) before any port is bound or connection opened.
- **R7** (P10) When the API application starts (its `lifespan`), the API service shall call `ensure_secure_settings`
  before connecting to the database, so start-up fails with `InsecureSettingsError` and no connection is opened.
- **R8** (P10) The repository's `.env.example` shall contain the line `APP_ENV=local`, and settings loaded from it shall
  pass `ensure_secure_settings` (the documented local setup keeps starting).

## Decisions
- Environments that skip the guard are exactly `local` and `test` (after `strip().lower()`); anything else enforces it —
  fail closed on typos — source: decisions.md OPEN "Should `app_env` values other than `local` include `test`?" (P10).
  contracts.md:86 says `!= "local"`; Change 1 aligns the CONTRACTS.md text with the decisions.md default.
- The guard scans every `str` field for `change-me` instead of a fixed list, so a setting added later with the same
  placeholder convention is caught without editing the guard — source: `shared/config.py:34,35,76,94,98,155` share the
  prefix; prd.md requirement 10 "any secret still has a `change-me` default".
- Empty secrets are not refused: every secret check already fails closed on an empty value
  (`shared/security/internal_auth.py:18-20`, `services/api_service/dependencies.py:65-70`,
  `shared/security/signatures.py:22-24`), and `.env.example:55` documents an empty `JWT_SECRET` as "logins disabled" —
  source: P10 scope is `change-me` only.
- The guard is a pure module (`shared/security/secret_guard.py`) that reads only the `Settings` object it is given; it
  never reads `os.environ` — source: `.claude/rules/python-services.md`, `.claude/scripts/repo-checks.sh`
  "settings-not-environ". The error names fields only — source: CONTRACTS.md golden rule 8 (`docs/CONTRACTS.md:41`).
- The API calls the guard in `lifespan`, not in `create_app()`: `create_app()` runs at import time
  (`services/api_service/main.py:118`) and many tests import `app`; `lifespan` is the API's start-up and runs before
  `Database.connect` (`main.py:58-59`) — source: contracts.md "Called by `run_worker` and `api_service` start-up".
- No extra logging is added: the exception message (field names only) is what the operator sees — the Python traceback
  for a worker (`asyncio.run` in `run_worker`, `shared/worker_runner.py:136`), uvicorn's start-up error log for the API
  (uvicorn exits non-zero when lifespan start-up fails) — source: P10 asks for refusal, not a new log format.
- `InsecureSettingsError` subclasses `RuntimeError`; the runner and `lifespan` do not catch it — source: P10.

## Contracts
Settings (`shared/config.py`, appended block; read by `shared/security/secret_guard.py`):
```python
# --- environment (001-architecture-revamp T02: start-up secret guard) ---
# "local" / "test" = developer machine or CI: change-me placeholders allowed.
# Anything else (staging, production, ...) refuses to start while a change-me placeholder is set.
app_env: str = "local"
```
Guard module (`shared/security/secret_guard.py`, new; callers `shared/worker_runner.py::_main`,
`services/api_service/main.py::lifespan`):
```python
INSECURE_MARKER = "change-me"                      # compared case-insensitively
SKIP_GUARD_ENVIRONMENTS = frozenset({"local", "test"})

class InsecureSettingsError(RuntimeError):
    """The service must not start: settings still hold change-me placeholders."""

def find_insecure_secrets(settings: Settings) -> list[str]: ...
    # field names only, Settings declaration order (type(settings).model_fields), each once, never values

def ensure_secure_settings(settings: Settings) -> None: ...
    # returns None when settings.app_env.strip().lower() in SKIP_GUARD_ENVIRONMENTS or nothing is insecure;
    # otherwise raises InsecureSettingsError(
    #   f"refusing to start: app_env={settings.app_env!r} but these settings still hold a change-me "
    #   f"placeholder: {', '.join(names)}")
```
`.env.example` (appended block):
```
# Environment: "local" / "test" allow the change-me secrets above; any other value
# (staging, production) refuses to start until every change-me value is replaced.
APP_ENV=local
```
`docs/CONTRACTS.md` appended section "Start-up secret guard (001-architecture-revamp T02)": `APP_ENV` rule
(`app_env.strip().lower()` not in `{local, test}` → enforced), who calls the guard, the error names fields only. No
migration, event, route or job changes.

## Changes
1. `docs/CONTRACTS.md` — append the section "Start-up secret guard (001-architecture-revamp T02)" with the Contracts
   above (setting, skip environments `local` + `test`, call sites, error text names fields only); no migration row
   (T02 reserves none).
2. `shared/config.py` — append the commented `app_env` block at the end of the `Settings` class body.
3. `shared/security/secret_guard.py` (new) — constants, `InsecureSettingsError`, `find_insecure_secrets`,
   `ensure_secure_settings` exactly as in Contracts; module docstring in the style of `shared/security/redaction.py:1-13`.
4. `shared/worker_runner.py` — in `_main`, call `ensure_secure_settings(settings)` immediately after `setup_logging(...)`
   (:94) and before `setup_tracing` (:95); update the module docstring's "run_worker handles" list.
5. `services/api_service/main.py` — in `lifespan`, call `ensure_secure_settings(settings)` right after
   `settings = get_settings()` (:56) and before `Database(...)` (:58).
6. `.env.example` — append the commented `APP_ENV=local` block.
7. `tests/test_secret_guard.py` (new) — TP01-TP09, pure, no Docker.
8. `tests/test_worker_runner.py` (new) — TP10, no Docker.
9. `tests/test_api_service_main.py` (new) — TP11, no Docker.

Test isolation for every row: `monkeypatch.delenv` `APP_ENV` and the six secret variables (`ADMIN_API_KEY`,
`VAPI_WEBHOOK_SECRET`, `INTERNAL_API_TOKEN`, `COMMERCE_WEBHOOK_SECRET`, `PAYMENT_WEBHOOK_SECRET`, `JWT_SECRET`) and build
`Settings(_env_file=None, ...)` unless the row loads a file, so a developer shell or CI export cannot change results.

## Edge cases
- **E1** `APP_ENV` unset → `app_env == "local"` → guard passes; compose stack unchanged (R1, R3, R8).
- **E2** `APP_ENV=" Local "` or `TEST` → treated as local / test (R3).
- **E3** `APP_ENV=prod` (typo), `APP_ENV=` (empty) → enforced (R4).
- **E4** Placeholder in other case, e.g. `JWT_SECRET=Change-Me-later` → flagged (R2).
- **E5** Empty secret (`JWT_SECRET=` = logins disabled, `VAPI_API_KEY=`) → not flagged (R2).
- **E6** All six secrets replaced, production → start-up continues (R5).
- **E7** Error message must not leak a value: with defaults it never contains `change-me-admin-key` etc. (R4).
- **E8** Each flagged field listed once, in declaration order (R2).

## Test plan
TDD order: contracts and pure logic first, then service, then entry point. One row = one test.
- **TP01** (R1, E1) With `APP_ENV` deleted, `Settings(_env_file=None).app_env == "local"`; with `monkeypatch.setenv("APP_ENV", "production")` → `"production"` · `tests/test_secret_guard.py`
- **TP02** (R2, E8) Default `Settings(_env_file=None)` → `find_insecure_secrets` returns exactly `["admin_api_key", "vapi_webhook_secret", "internal_api_token", "commerce_webhook_secret", "payment_webhook_secret", "jwt_secret"]` (declaration order, each name once) · `tests/test_secret_guard.py`
- **TP03** (R2, E4) Six strong values except `jwt_secret="Change-Me-later"` → `["jwt_secret"]`; all six strong → `[]` · `tests/test_secret_guard.py`
- **TP04** (R2, E5) Five strong values, `jwt_secret=""`, `vapi_api_key=""` → `[]` · `tests/test_secret_guard.py`
- **TP05** (R3, E2) Default secrets with `app_env` in `"local"`, `"test"`, `" Local "`, `"TEST"` → `ensure_secure_settings` returns `None` · `tests/test_secret_guard.py`
- **TP06** (R4, E7) Default secrets, `app_env="production"` → raises `InsecureSettingsError`; message contains `production` and all six field names, and none of the six default values (e.g. not `change-me-admin-key`) · `tests/test_secret_guard.py`
- **TP07** (R4, E3) Default secrets with `app_env` in `"staging"`, `"prod"`, `""` → raises `InsecureSettingsError` · `tests/test_secret_guard.py`
- **TP08** (R5, E6) Six strong secrets, `app_env="production"` → returns `None` · `tests/test_secret_guard.py`
- **TP09** (R8) The file `<repo root>/.env.example` has a line exactly `APP_ENV=local` (read with `dotenv_values`); with `APP_ENV` deleted from the environment, `Settings(_env_file="<repo root>/.env.example")` has `app_env == "local"` and `ensure_secure_settings` returns `None` · `tests/test_secret_guard.py`
- **TP10** (R6) `shared.worker_runner.get_settings` monkeypatched to return `Settings(_env_file=None, app_env="production", database_url="postgresql://x:y@127.0.0.1:1/none", telemetry_enabled=False, metrics_port=<free port>)` with default secrets; `asyncio.run(_main(factory))` raises `InsecureSettingsError` (not a connection error, so the guard ran before the database); afterwards `<free port>` can still be bound (the metrics server never started), and the factory's own list of built workers is empty · `tests/test_worker_runner.py`
- **TP11** (R7) `services.api_service.main.get_settings` monkeypatched to the same insecure production settings; entering `with TestClient(create_app()):` raises `InsecureSettingsError` (not a database connection error) · `tests/test_api_service_main.py`

- **TP12** (R2, R4) With six strong secrets and optional `vapi_api_key="prefix-Change-Me-middle-change-me-tail"`, `smtp_password="smtp-CHANGE-ME-private"`, scanning returns exactly `["vapi_api_key", "smtp_password"]` once each in declaration order; production refusal contains neither value · `tests/test_secret_guard.py`
- **TP13** (R6) Insecure production settings with tracing enabled and `setup_tracing` replaced by a function raising `AssertionError`: worker startup still raises `InsecureSettingsError`, proving refusal precedes tracing · `tests/test_worker_runner.py`
- **TP14** (R2, R5) Build secure production settings, then export `APP_ENV=local` and `JWT_SECRET=change-me-after-construction`: scanning the supplied object remains empty and the guard returns `None` · `tests/test_secret_guard.py`

## Out of scope
- Rotating or generating real secrets, secret managers — operations, not this feature.
- Local twin services that start with plain uvicorn (`commerce_mock`, `sms_gateway_mock`, `embedding_service`,
  `voice_simulator`) and the one-off `shared.database.migrate` — see Q1.
- Non-placeholder dev credentials (`minio_secret_key`, `stripe_api_key`, `twilio_auth_token`) — see Q3.
- README §7 / `ARCHITECTURE_REVIEW.md` F3 status — T17 updates them once (decisions.md).

## Open questions
- **Q1** Should the four local twin services and `migrate` also run the guard? They start without `run_worker`
  (`services/voice_simulator/main.py:55-56`, `services/commerce_mock/main.py:64-66`, `services/sms_gateway_mock/main.py:61-63`,
  `services/embedding_service/main.py:93-95`) and are outside T02's file ownership — default: not guarded in this task
  (they are local stand-ins for Vapi / commerce / Twilio / embeddings and are never deployed outside local; `migrate`
  uses only `database_url`); T17 lists this in README §7 — blocks: nothing.
- **Q2** Should an empty secret also be refused outside local? — default: no; every secret check already fails closed
  on empty and an empty `JWT_SECRET` is the documented way to disable logins (`.env.example:55`) — blocks: nothing.
- **Q3** Should dev-only credential defaults that are not `change-me` (`minio_secret_key="voiceagent-secret"`,
  `stripe_api_key="sk_test_local"`, `twilio_auth_token="local-twilio-token"`) be refused too? — default: no; they are
  only used when that provider is selected, and P10 is scoped to `change-me` — blocks: nothing.
- **Q4** `shared/README.md` lists shared infrastructure but is not in T02's ownership — default: the new module is
  documented in the CONTRACTS.md block only; README listing left to T17 — blocks: nothing.

## Verification
The exact commands, from `.claude/CLAUDE.md` § Verify, that prove this spec is done.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-02
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_secret_guard.py tests/test_worker_runner.py tests/test_api_service_main.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-02 e71dc9b
# After merge, from the main checkout only (a worktree never runs docker compose): every worker's start-up changed
docker compose up -d --build api scheduler task-queue call-dispatcher outbox-relay workflow-engine call-lifecycle post-call-processor usage-metering billing notification audit-writer event-telemetry && docker compose ps
```
