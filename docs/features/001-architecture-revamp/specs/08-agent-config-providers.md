# Spec 08 — Agent config providers and simulator shape

Feature: 001-architecture-revamp · Task: T08 · Tier: standard · P: P5, P14 · Depends: —

## Problem
`build_assistant` hard-codes the model provider `openai` and the voice provider `vapi` (`shared/voice/assistant_builder.py:55`, `:62`); only the model name and voice id come from the agent config, and the agent config has no provider fields (`services/api_service/agent_configs/schemas.py:11-64`, `repository.py:16`). Steps 12-15 and 24 run inside Vapi and are never exercised locally, and no checklist tells a person how to check them with real Vapi (G5, `docs/ARCHITECTURE_REVIEW.md:693-698`). The simulator also guesses four result shapes for the knowledge tool (`services/voice_simulator/scenarios/base.py:108-128`, S18). When this task is done each config version stores `llm_provider` / `voice_provider` (validated, defaults `openai` / `vapi`), `build_assistant` reads them, the README has a manual Vapi checklist, and `find_first_article` reads `result["articles"]` only.

## Requirements
- **R1** (P5) Migration 018 shall add `agent_configs.llm_provider TEXT NOT NULL DEFAULT 'openai'` and `voice_provider TEXT NOT NULL DEFAULT 'vapi'`, and nullable `llm_provider` / `voice_provider` on `agent_config_versions`, without changing existing rows' other values; applying its SQL twice is a no-op.
- **R2** (P5) When a tenant creates an agent config, the agent-config service shall store `llm_provider` and `voice_provider` from the request (defaults `openai` / `vapi`) on the config and on its version-1 snapshot, and return them in `AgentConfigOut`.
- **R3** (P5) When a tenant updates `llm_provider` or `voice_provider` to a different value, the service shall create a new version whose snapshot holds both providers, list the changed provider fields in `changed_fields` and in the `config.updated` event payload, and return the new values.
- **R4** (P5) When an update sends the provider values already stored, the service shall create no new version and emit no event.
- **R5** (P5) If a create or update request carries a provider value outside the allowed set, then the API shall answer 422 naming the field, and nothing shall be written.
- **R6** (P5) If a tenant reads, updates or lists versions of another tenant's config, then the API shall answer 404 (same as a missing id) and the other tenant's config shall stay unchanged.
- **R7** (P5) `build_assistant` shall set `model.provider` from `agent_config["llm_provider"]` and `voice.provider` from `agent_config["voice_provider"]`, using `openai` / `vapi` when the key is missing, None or empty; its signature stays unchanged.
- **R8** (P5) The built-in fallback config shall carry `llm_provider="openai"` and `voice_provider="vapi"`.
- **R9** (P5) `AgentConfigVersionOut` shall return `llm_provider` / `voice_provider`, as None for versions saved before migration 018.
- **R10** (P5) The README shall contain a "Manual Vapi test checklist" section that walks a person through workflow steps 12, 13, 14, 15 and 24 against real Vapi, including how to switch `llm_provider` / `voice_provider` and confirm the provider Vapi used.
- **R11** (P14) `find_first_article` shall return the first dict inside `tool_result["articles"]` when `tool_result` is a dict whose `articles` is a list, and None for every other shape (list, `results`/`items`/`matches`, bare `title` dict, `{"error": ...}`, None, empty `articles`).
- **R12** (P5) If a caller with a read-only role (`viewer`) sends `POST /api/agent-configs` or `PUT /api/agent-configs/{id}` with provider fields, then the API shall answer 403 and nothing shall be written.
- **R13** (P5) The schemas shall accept a provider only by exact, case-sensitive match against the allow-list, without trimming (`"OpenAI"`, `" openai "` → 422).

## Decisions
- Provider allow-lists live in `shared/voice/assistant_builder.py` as `SUPPORTED_LLM_PROVIDERS` and `SUPPORTED_VOICE_PROVIDERS` (tuples), imported by `agent_configs/schemas.py` the way `ALL_TOOL_NAMES` already is (`schemas.py:8`, `assistant_builder.py:13-15`) — source: code; the values themselves are Q1.
- Validation happens only at the API boundary (pydantic `field_validator` → 422, exact case-sensitive match, R13); contracts.md row 018 declares plain `TEXT` columns and this spec adds no CHECK, so widening the list needs no migration; `build_assistant` passes stored values through — source: contracts.md row 018, Q2.
- The config fields `llm_provider` / `voice_provider` (which model / voice vendor Vapi uses) are separate from the settings `Settings.voice_provider` (`simulator` | `vapi`, the phone side, `shared/config.py:43`) and T07's `Settings.llm_provider` (`fake` | `anthropic`, post-call LLM client, contracts.md settings); the names are fixed by contracts.md (`build_assistant` row), so the README checklist and the `assistant_builder.py` docstring each say "agent-config field, not the `VOICE_PROVIDER` / `LLM_PROVIDER` env var" — source: contracts.md, `shared/config.py:43`; rename option is Q5.
- Deploy order is the guard for 018: the new INSERT/UPDATE statements and the required `AgentConfigOut` fields need the columns, and `docker compose up` runs the `migrate` service before `api` / `call-dispatcher` (`docker-compose.yml:155-177`) — source: code.
- Test files are named after the module under test (`tests/test_assistant_builder.py`, `tests/test_voice_simulator_scenarios_base.py`, `tests/test_agent_config_schemas.py`, `tests/test_agent_config_service.py`, `tests/test_agent_config_routes.py`, `tests/test_agent_config_repository.py`, `tests/test_readme.py`); existing `tests/test_voice_tool_catalog.py` / `tests/test_agent_configuration_updates.py` are not edited (task may only add test files) — source: `.claude/rules/tests.md`, task brief.
- Provider fields join `VERSIONED_FIELDS`, so they are snapshotted and versioned like `llm_model` / `voice_id` — source: P5 "stores LLM and voice providers", `workflow.md:26` "per config version", `repository.py:16`.
- Version rows saved before 018 keep NULL providers (contracts.md: "same nullable columns on `agent_config_versions`"); no backfill — source: contracts.md row 018, Q3.
- The checklist is a `###` subsection inside README §5 "Real phone calls with Vapi", so §6/§7 numbering (used by T17 as "README §7") does not move — source: `README.md:154-174`, workflow.md T17.
- `find_first_article` reads the tool's fixed shape — source: `api_service/tools/search_knowledge_base.py:51-53`, S18 (`docs/ARCHITECTURE_REVIEW.md:755`).

## Contracts
DB — `db/migrations/018_agent_config_providers.sql` (new); readers: `agent_configs/repository.py`, `agent_configs/cache.py` (`SELECT *`), dispatcher `call_dispatcher/eligibility_repository.py:85-100` (`SELECT *`):
```sql
-- 018 - model and voice provider per agent config version (G5, S16)
ALTER TABLE agent_configs ADD COLUMN IF NOT EXISTS llm_provider   TEXT NOT NULL DEFAULT 'openai';
ALTER TABLE agent_configs ADD COLUMN IF NOT EXISTS voice_provider TEXT NOT NULL DEFAULT 'vapi';
ALTER TABLE agent_config_versions ADD COLUMN IF NOT EXISTS llm_provider   TEXT;   -- NULL = saved before 018
ALTER TABLE agent_config_versions ADD COLUMN IF NOT EXISTS voice_provider TEXT;
```
Allow-lists and builder (callers: `api_service/webhooks/handlers.py` inbound, `call_dispatcher` outbound, `agent_configs/schemas.py`):
```python
# shared/voice/assistant_builder.py
DEFAULT_LLM_PROVIDER = "openai"
DEFAULT_VOICE_PROVIDER = "vapi"
SUPPORTED_LLM_PROVIDERS = ("openai", "anthropic", "google", "groq", "azure-openai")                 # Q1
SUPPORTED_VOICE_PROVIDERS = ("vapi", "11labs", "azure", "cartesia", "deepgram", "openai", "playht")  # Q1
def build_assistant(agent_config, server_url, webhook_secret, customer_name=None, call_reason=None) -> dict  # unchanged
#   "model": {"provider": agent_config.get("llm_provider") or DEFAULT_LLM_PROVIDER, ...}
#   "voice": {"provider": agent_config.get("voice_provider") or DEFAULT_VOICE_PROVIDER, "voiceId": ...}
```
HTTP (tenant API, `X-Api-Key`; shapes add two fields):
```
POST /api/agent-configs        body AgentConfigCreate + {"llm_provider"?: str = "openai", "voice_provider"?: str = "vapi"}  -> 201 AgentConfigOut
PUT  /api/agent-configs/{id}   body AgentConfigUpdate + {"llm_provider"?: str|null, "voice_provider"?: str|null}          -> 200 AgentConfigOut
GET  /api/agent-configs, /{id} -> AgentConfigOut + {"llm_provider": str, "voice_provider": str}
GET  /api/agent-configs/{id}/versions -> [AgentConfigVersionOut + {"llm_provider": str|null, "voice_provider": str|null}]
422 when a provider is not in the allow-list (detail names the field); 404 for another tenant's id or a missing id
```
Schemas / repository:
```python
# services/api_service/agent_configs/schemas.py
class AgentConfigCreate:  llm_provider: str = DEFAULT_LLM_PROVIDER;  voice_provider: str = DEFAULT_VOICE_PROVIDER   # validated
class AgentConfigUpdate:  llm_provider: str | None = None;          voice_provider: str | None = None             # validated when not None
class AgentConfigOut:     llm_provider: str;                         voice_provider: str
class AgentConfigVersionOut: llm_provider: str | None;               voice_provider: str | None
# services/api_service/agent_configs/repository.py
VERSIONED_FIELDS = ["name", "system_prompt", "first_message", "voice_id", "llm_model", "enabled_tools",
                    "llm_provider", "voice_provider"]
# insert_agent_config / update_agent_config_content / insert_version_snapshot write both columns
```
Events: `config.created` / `config.updated` payload shape unchanged; `changed_fields` may now contain `"llm_provider"` / `"voice_provider"`.

Simulator (caller `voice_simulator/scenarios/base.py:55`; producer `api_service/tools/search_knowledge_base.py:51-53`):
```python
def find_first_article(tool_result) -> dict | None   # dict with list "articles" -> first dict in it; anything else -> None
```
`docs/CONTRACTS.md`:
```
Migrations table, new row after 015:
| 018_agent_config_providers.sql | 001 T08 | `agent_configs.llm_provider` (default 'openai'), `voice_provider` (default 'vapi'); nullable copies on `agent_config_versions` |
Appended block "### Agent config providers (001 T08)": the two fields, their allow-lists (assistant_builder.py), 422 on others,
build_assistant reads them (defaults openai / vapi), versioned like llm_model.
```

## Changes
1. `docs/CONTRACTS.md` — add the 018 row to "Migrations (reserved numbers)" after the 015 row (on merge keep every task's row, in number order) and append the block "Agent config providers (001 T08)" at the end of the file.
2. `db/migrations/018_agent_config_providers.sql` (new) — SQL from Contracts, header like `db/migrations/015_post_call_processing.sql`.
3. `shared/voice/assistant_builder.py` — defaults, allow-lists, read the two fields (R7); module docstring :8-10 updated and says these are agent-config fields, not the `VOICE_PROVIDER` / `LLM_PROVIDER` env vars.
4. `services/api_service/agent_configs/fallback.py` — add the two keys (R8).
5. `services/api_service/agent_configs/schemas.py` — fields and `field_validator`s (R2, R5, R9).
6. `services/api_service/agent_configs/repository.py` — `VERSIONED_FIELDS`, three INSERT/UPDATE statements (R2, R3).
7. `services/api_service/agent_configs/service.py` — no logic change expected (`model_dump` and `find_changed_fields` pick the fields up); docstring mentions providers. Routes unchanged.
8. `services/voice_simulator/scenarios/base.py` — `find_first_article` reads `articles` only; docstring says the shape is fixed by `search_knowledge_base` (R11).
9. `README.md` — new `### Manual Vapi test checklist` at the end of §5 (R10): (a) prerequisites = §5 steps 1-4 and an active config; (b) step 12/13: call the tenant number, say a known sentence, confirm Vapi's transcript and our `call_messages` (`GET /api/calls/{id}`) show it; (c) step 14: ask a question needing a tool, confirm a `tool-calls` webhook and a `tool_invocations` row; (d) step 15: ask a greeting / small-talk question, confirm no new `tool_invocations` row for that turn; (e) step 24: confirm the spoken reply uses the config's voice; (f) set the agent-config fields (not the env vars) with one `PUT /api/agent-configs/{id}` that also sends a matching `llm_model` and `voice_id` — e.g. `{"llm_provider": "anthropic", "llm_model": "<an Anthropic model id listed by Vapi>", "voice_provider": "11labs", "voice_id": "<an ElevenLabs voice id>"}` — then activate, call again, and confirm in the Vapi call log that `assistant.model.provider` / `assistant.voice.provider` match; (g) where a mismatch shows: the Vapi call log error and the call's `ended_reason` / `status` in `GET /api/calls/{id}`.
10. `tests/test_assistant_builder.py` (new) — TP01-TP04.
11. `tests/test_voice_simulator_scenarios_base.py` (new) — TP05-TP06, TP22.
12. `tests/test_agent_config_schemas.py` (new) — TP07-TP08.
13. `tests/test_agent_config_service.py` (new) — TP09-TP11 (repo's fake-store pattern).
14. `tests/test_agent_config_routes.py` (new) — TP13-TP17, TP23-TP24 (in-process routes, fake store, no Docker).
15. `tests/test_agent_config_repository.py` (new) — TP18-TP20 (Postgres, rolled-back transaction).
16. `tests/test_readme.py` (new) — TP21.

## Edge cases
- **E1** Old rows after 018 → `openai` / `vapi` (column defaults); old version rows → NULL providers (R1, R9).
- **E2** Unknown provider in a request (`"llm_provider": "gpt"`, `""`) → 422, nothing written (R5).
- **E3** Update with `"llm_provider": null` → treated as "not sent" (`exclude_none`, `service.py:73`) → no change (R4).
- **E4** Same provider values re-sent → no new version, no event (R4).
- **E5** Another tenant's config id on GET / PUT / versions → 404, other tenant unchanged (R6).
- **E6** Config dict without provider keys (fallback before this change, older cached rows, dispatcher rows) → defaults (R7).
- **E7** A provider stored outside the allow-list (written by SQL) → passed through unchanged by `build_assistant` (Q2).
- **E9** `"OpenAI"` / `" openai "` → 422 (R13).
- **E10** Viewer role writing providers → 403, nothing written (R12).
- **E11** Provider switched without a matching `llm_model` / `voice_id` → accepted by us (Q4); Vapi rejects or the call fails; visible in the Vapi call log and `GET /api/calls/{id}` (R10).
- **E8** Knowledge tool error or unexpected shape in the simulator → None → "I could not find an article" sentence (`base.py:56-61`) (R11).

## Test plan
TDD order: pure logic (builder, simulator helper, schemas) first, then service with the repo's fake-store pattern (`tests/test_agent_configuration_updates.py:20-99`), then routes in-process, then SQL against Postgres. Route tests mount `agent_configs.routes.router` on a fresh `FastAPI()` and override `require_tenant` / `require_writer` with a `TenantContext` of acme or globex and `get_agent_config_service` with a service over the fake store; they use `fastapi.testclient.TestClient`. Postgres tests build `Database(get_settings().database_url)`, take one connection with `database.pool.acquire()` (so `jsonb` codecs are set), begin a transaction, `SET LOCAL lock_timeout = '3s'` (a `LockNotAvailableError` skips with "dev database busy"), execute the 018 SQL, run the repository functions on that connection for demo tenant acme and roll back; they skip when Postgres is unreachable. Rows marked *regression guard* pass on today's code; every other row fails without the change.
- **TP01** (R7) config with `llm_provider="anthropic"`, `voice_provider="11labs"` → `assistant["model"]["provider"] == "anthropic"`, `assistant["voice"]["provider"] == "11labs"` · `tests/test_assistant_builder.py`
- **TP02** (R7, E6) *regression guard* config without the keys, and one with both None / `""` → `openai` / `vapi` · `tests/test_assistant_builder.py`
- **TP03** (R8) `build_assistant(dict(FALLBACK_AGENT_CONFIG), ...)` → `openai` / `vapi`, and the fallback dict has both keys · `tests/test_assistant_builder.py`
- **TP04** (R7, E7) config with `llm_provider="custom-x"` → passed through as `"custom-x"` · `tests/test_assistant_builder.py`
- **TP05** (R11) *regression guard* `{"found": 1, "articles": [{"title": "Returns", "content": "..."}]}` → that dict; `{"articles": ["x", {"title": "B"}]}` → `{"title": "B"}` · `tests/test_voice_simulator_scenarios_base.py`
- **TP06** (R11, E8) `[{"title": "A"}]`, `{"results": [{"title": "A"}]}`, `{"items": [...]}`, `{"matches": [...]}`, `{"title": "A"}`, `{"error": "x"}`, `{"articles": []}`, `{"articles": "x"}`, `None` → each None · `tests/test_voice_simulator_scenarios_base.py`
- **TP07** (R2) `AgentConfigCreate(name, system_prompt, first_message)` → `llm_provider == "openai"`, `voice_provider == "vapi"` · `tests/test_agent_config_schemas.py`
- **TP08** (R5, R13, E2, E9) `AgentConfigCreate(..., llm_provider="gpt")`, `(..., llm_provider="OpenAI")`, `(..., llm_provider=" openai ")`, `(..., voice_provider="")` and `AgentConfigUpdate(llm_provider="nope")` → `pydantic.ValidationError` naming the field; every value in both allow-lists is accepted · `tests/test_agent_config_schemas.py`
- **TP09** (R2) service `create_config` with `llm_provider="anthropic"` → returned dict and the version-1 snapshot both hold `anthropic` / `vapi`; snapshot `changed_fields` includes both provider names · `tests/test_agent_config_service.py`
- **TP10** (R3) `update_config(voice_provider="11labs")` → version +1, snapshot holds `llm_provider` and `voice_provider="11labs"`, `config.updated` payload `changed_fields == ["voice_provider"]`, event `tenant_id` == acme · `tests/test_agent_config_service.py`
- **TP11** (R4, E3, E4) `update_config` re-sending the stored providers, and one sending `llm_provider=None` → version unchanged, no snapshot, no event · `tests/test_agent_config_service.py`
- **TP13** (R5) route `POST /api/agent-configs` with `"llm_provider": "gpt"` → 422, body detail mentions `llm_provider`; the fake store has no new config · `tests/test_agent_config_routes.py`
- **TP14** (R5) route `PUT /api/agent-configs/{acme_id}` with `"voice_provider": "robot"` as acme → 422; stored config and version unchanged · `tests/test_agent_config_routes.py`
- **TP15** (R3) route `PUT /api/agent-configs/{acme_id}` with `"llm_provider": "anthropic"` as acme → 200, body `llm_provider == "anthropic"`, `version` +1 · `tests/test_agent_config_routes.py`
- **TP16** (R6, E5) as globex: `GET /api/agent-configs/{acme_id}`, `PUT /api/agent-configs/{acme_id}` (`"llm_provider": "anthropic"`), `GET /api/agent-configs/{acme_id}/versions` → each 404; acme config still `openai`, acme's version count and the fake store's event list unchanged · `tests/test_agent_config_routes.py`
- **TP17** (R9) route `GET /api/agent-configs/{acme_id}/versions` as acme with one fake version row lacking provider values (None) and one with them → 200, first item's providers `null`, second's set · `tests/test_agent_config_routes.py`
- **TP18** (R1, E1) Postgres: insert an acme config row with the pre-018 column list, then execute the 018 SQL twice → no error; that row reads `openai` / `vapi`; a pre-existing version row reads NULL providers; other columns unchanged · `tests/test_agent_config_repository.py`
- **TP19** (R2) Postgres: `insert_agent_config` with `llm_provider="anthropic"`, `voice_provider="11labs"`, then `insert_version_snapshot` → both rows hold the values; `get_agent_config(conn, acme, id)` returns them; `get_agent_config(conn, globex, id)` returns None · `tests/test_agent_config_repository.py`
- **TP20** (R3) Postgres: `update_agent_config_content` with `voice_provider="cartesia"` → `RETURNING` row and a re-read hold `cartesia`; a globex-scoped update of the acme id returns None and changes nothing · `tests/test_agent_config_repository.py`
- **TP21** (R10) `README.md` contains the heading `### Manual Vapi test checklist`, and the text under it names steps 12, 13, 14, 15 and 24 and the fields `llm_provider` and `voice_provider` · `tests/test_readme.py`
- **TP22** (R11, E8) `search_knowledge` on a minimal concrete `CallScenario` subclass (it is an ABC, `base.py:23`) with a small fake webhook client whose `call_tool` returns `{"error": "x"}`, then `{"results": [{"title": "A"}]}` → both return the sentence starting "I could not find an article"; with `{"articles": [{"title": "A", "content": "c"}]}` → "According to our article 'A': c" · `tests/test_voice_simulator_scenarios_base.py`
- **TP23** (R2) as acme: `POST /api/agent-configs` with `"llm_provider": "anthropic"` → 201, body `anthropic` / `vapi`; `GET /api/agent-configs/{id}` and `GET /api/agent-configs` show the same values; the fake store's `config.created` event has `changed_fields` containing `llm_provider` and `voice_provider` · `tests/test_agent_config_routes.py`
- **TP24** (R12, E10) only `require_tenant` overridden with `TenantContext(acme, role="viewer")` (real `require_writer`): `POST` and `PUT /api/agent-configs/{acme_id}` with `"llm_provider": "anthropic"` → 403; the fake store's config, versions and events unchanged · `tests/test_agent_config_routes.py`

- **TP25** (R3) updating both providers creates one complete version and event listing both fields · `tests/test_agent_config_service.py`
- **TP26** (R3, R4) explicit null alongside a provider change preserves the null field and versions only the change · `tests/test_agent_config_service.py`
- **TP27** (R11) articles with no dictionaries returns None; empty first dictionary returns {} rather than a later dictionary · `tests/test_voice_simulator_scenarios_base.py`

## Out of scope
- Cross-field checks (e.g. `llm_model` valid for `llm_provider`, `voice_id` valid for `voice_provider`) — Q4.
- Running steps 12-15 and 24 automatically — they are inside Vapi; G5 asks for a manual checklist.
- Dispatcher changes: outbound already reads `SELECT *` (`call_dispatcher/eligibility_repository.py:85-100`).
- `docs/ARCHITECTURE_REVIEW.md` G5 / S16 / S18 status and `docs/architecture_insights.html` — T17.
- Config-first inbound (`webhooks/*`) — T01.
- Service-level wrong-tenant update (former TP12) — already covered by `tests/test_agent_configuration_updates.py:136-144`; the route-level TP16 covers R6.

## Open questions
- **Q1** Which provider names are allowed? Not verified against Vapi's current API reference in this spec. — default: `llm_provider ∈ {openai, anthropic, google, groq, azure-openai}`, `voice_provider ∈ {vapi, 11labs, azure, cartesia, deepgram, openai, playht}` (names as used in Vapi's `assistant.model.provider` / `assistant.voice.provider`); the builder of this task confirms them in Vapi's API reference before merge and records the source in decisions.md — blocks: R5.
- **Q2** A stored value outside the allow-list (written by SQL): pass through or replace with the default? — default: pass through unchanged (Vapi then reports the error; replacing silently would hide a misconfiguration) — blocks: nothing.
- **Q3** Backfill `agent_config_versions` providers with `openai` / `vapi` (what was actually sent)? — default: no; contracts.md defines the columns as nullable and NULL means "saved before 018" — blocks: R9.
- **Q4** Validate that `llm_model` / `voice_id` fit the chosen providers? — default: no (out of scope); the README checklist tells the person to send a matching pair and where a mismatch shows (E11) — blocks: nothing.
- **Q5** The config field names collide with the env settings `VOICE_PROVIDER` (phone side) and T07's `LLM_PROVIDER` (post-call client). Rename the config fields (e.g. `model_provider` / `tts_provider`)? — default: keep the names fixed by contracts.md and disambiguate in docs/docstrings — blocks: nothing.

## Verification
Run from the worktree root `.claude/worktrees/001-architecture-revamp-08` with the main checkout's venv.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-08
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_assistant_builder.py tests/test_voice_simulator_scenarios_base.py tests/test_agent_config_schemas.py tests/test_agent_config_service.py tests/test_agent_config_routes.py tests/test_agent_config_repository.py tests/test_readme.py tests/test_voice_tool_catalog.py tests/test_agent_configuration_updates.py tests/test_agent_config_cache.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-08 e71dc9bd72e7a9bc3449143923c7fff99fe753f6
# after merge, from the main checkout (compose runs the migrate service before api / call-dispatcher):
docker compose up -d --build api call-dispatcher voice-simulator && docker compose ps
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
