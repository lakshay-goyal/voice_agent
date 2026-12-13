# Notes — Spec 08 agent config providers and simulator shape (T08, P5, P14)

Facts from `feat/workflow-alignment` @ e71dc9b. Every line was opened and checked.

## Assistant builder
- `shared/voice/assistant_builder.py:34-40` `build_assistant(agent_config, server_url, webhook_secret, customer_name=None, call_reason=None) -> dict`.
- `:54-61` `"model": {"provider": "openai", "model": agent_config.get("llm_model") or "gpt-4o-mini", ...}`; `:62` `"voice": {"provider": "vapi", "voiceId": agent_config.get("voice_id") or "Elliot"}` — both providers hard-coded (G5, S16; `docs/ARCHITECTURE_REVIEW.md:693-698`, `:753`).
- Module docstring :8-10 says configuring provider names "is a separate change".
- Callers: api inbound `webhooks/handlers.py:164-169`; dispatcher outbound reads the config with `SELECT * FROM agent_configs` (`call_dispatcher/eligibility_repository.py:85-100`, used at `dispatcher.py:124`), so new columns reach outbound `build_assistant` without dispatcher changes.
- `agent_configs/schemas.py:8` imports `ALL_TOOL_NAMES` from `assistant_builder` (re-export, `assistant_builder.py:13-15`) — the same module is the natural home of the provider allow-lists.

## Agent configs feature (owned by T08 in wave 1)
- Tables: `agent_configs` (`001_initial_schema.sql:25-36`; `voice_id TEXT NOT NULL`, `llm_model TEXT NOT NULL`), `version` (`003_agent_configs_campaigns.sql:20`), `agent_config_versions` (`003:22-37`, full snapshot: name, system_prompt, first_message, voice_id, llm_model, enabled_tools, changed_fields).
- `agent_configs/schemas.py:11-20` `AgentConfigCreate` (voice_id "jennifer", llm_model "gpt-4o-mini" defaults); `:23-32` `AgentConfigUpdate` (all optional); `:35-49` `AgentConfigOut`; `:52-64` `AgentConfigVersionOut`. No provider fields, no validation of model/voice values.
- `agent_configs/repository.py:16` `VERSIONED_FIELDS = ["name","system_prompt","first_message","voice_id","llm_model","enabled_tools"]`; `:19-37` `insert_agent_config` (explicit column list); `:40-60` `update_agent_config_content` (explicit SET list); `:63-84` `insert_version_snapshot` (explicit column list); `:120-133` `get_agent_config` / `get_default_agent_config` are `SELECT *`.
- `agent_configs/service.py:47-69` `create_config` (`body.model_dump()` → insert + snapshot with all VERSIONED_FIELDS + `config.created`); `:71-99` `update_config` (`model_dump(exclude_unset=True, exclude_none=True)`); `:101-122` `_save_content_changes` (lock, `find_changed_fields`, update, snapshot, `config.updated` with `changed_fields`); `:209-215` `find_changed_fields` iterates VERSIONED_FIELDS. Errors `AgentConfigNotFoundError` :31-32 (another tenant's id is "not found"), `DuplicateAgentConfigNameError` :35-36.
- `agent_configs/routes.py:44-118`: POST "" 201 (`require_writer`), GET "" / GET `/{id}` / GET `/{id}/versions` (`require_tenant`), PUT `/{id}` and POST `/{id}/activate` (`require_writer`); NotFound → 404, Duplicate → 409. Prefix `/api/agent-configs` (:35). Service built by `get_agent_config_service` :36-41.
- `agent_configs/fallback.py:9-21` `FALLBACK_AGENT_CONFIG` (id None, voice "jennifer", llm "gpt-4o-mini"); no provider keys.
- `agent_configs/cache.py` stores `dict(row)` (`:90-93`) — new columns flow through unchanged.
- `services/api_service/dependencies.py:40-46` `TenantContext(tenant_id, is_platform_admin=False, role=ROLE_ADMIN, user_id=None)`; `require_tenant` :84, `require_writer` :145.

## Tests to model
- `tests/test_agent_configuration_updates.py:20-99`: `ConfigurationStore` fake + `monkeypatch.setattr(service.repository, ...)`, `service.AgentConfigService(store, store, "test-api")`; wrong-tenant case :137-.
- `tests/test_agent_config_cache.py:1-40` fake DB / clock.
- Postgres skip pattern `tests/test_tenant_isolation.py:32-60`.

## Simulator shape (S18)
- `services/voice_simulator/scenarios/base.py:108-128` `find_first_article(tool_result)`: accepts a list, or a dict with `articles|results|items|matches`, or a dict with `title`; returns first dict.
- Only caller `scenarios/base.py:55` inside `search_knowledge` (:47-61); `call_tool` returns decoded result or `{"error": ...}` or None (`voice_simulator/webhook_client.py:114-139`).
- Tool's fixed shape `api_service/tools/search_knowledge_base.py:51-53`: `{"found": 0, "articles": [], "message": ...}` or `{"found": n, "articles": [...], "search_method": ...}`.

## README / checklist
- `README.md:154-160` §5 "Real phone calls with Vapi" (4 setup steps); §6 :162, §7 :174 ("README §7" is referenced by T17 — do not renumber).
- `docs/architecture_insights.html:236-239` STEPS 12 (customer talks, `call_session.user_says`), 13 (Vapi STT, no code of ours), 14 (LLM understands, `assistant.model` + `TOOL_DEFINITIONS`), 15 (no tool needed, direct reply); `:248` step 24 (Vapi LLM + TTS with `assistant.voice`). All "Inside Vapi".
- G5 fix text `docs/ARCHITECTURE_REVIEW.md:693-698`: "a short manual Vapi test checklist in the README; optionally add `llm_provider` / `voice_provider`".

## Contracts
- contracts.md: migration `018_agent_config_providers.sql` — `agent_configs.llm_provider TEXT NOT NULL DEFAULT 'openai'`, `voice_provider TEXT NOT NULL DEFAULT 'vapi'`; same nullable columns on `agent_config_versions`. `build_assistant` signature unchanged; defaults `openai` / `vapi`.
- `docs/CONTRACTS.md:51-69` migration table (last 015); API list `:224` agent-config routes (no field list).
- Migration runner `shared/database/migrate.py:22-47` (one transaction per file).
