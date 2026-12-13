# Notes — Spec 01 config-first inbound (T01, P1)

Facts from `feat/workflow-alignment` @ e71dc9b. Every line was opened and checked.

## Today's assistant-request order
- `services/api_service/webhooks/handlers.py:147-170` `_handle_assistant_request`: one transaction (:149) → `_resolve_tenant(conn, ...)` (:150) → `UnknownTenantError` when None (:151-152) → `_save_to_inbox(conn, normalizer.build_dedupe_key(message), ...)` (:153-155) → `get_or_create_call(conn, resolution, call_info, service_name)` (:157) → `find_customer_name` (:158-160). Commit. Only then `load_default_config(self.database, tenant_id)` (:163) and `build_assistant(...)` (:164-169).
- Other callers of `get_or_create_call`, all in `handlers.py`: tool envelope :130, transfer-destination :182, call envelope (status-update / end-of-call-report) :211. No caller outside `handlers.py` (grep `get_or_create_call` in services/tests/scripts).
- `_resolve_tenant(connection, call_info, message_type)` :96-110 only reads (metrics + log); `resolve_tenant` (`webhooks/tenant_resolver.py:80-111`) calls `repository.find_call_by_provider_id` / `find_call_by_id` / `find_tenant_by_phone_number` / `find_tenant_by_provider_phone_id` — `fetchrow` / `fetchval` only, so it works on `Database` too (`shared/database/connection.py:67-74` has `fetchrow`, `fetchval`).
- `TenantResolution(tenant_id, source, existing_call: dict | None)` `tenant_resolver.py:38-44`.

## Call resolver
- `webhooks/call_resolver.py:20-38` `get_or_create_call(connection, resolution, call_info, source_service) -> dict`: existing row → link provider id if empty (:30-35) else return the row unchanged (:36). Existing rows never get `agent_config_id` rewritten.
- `_create_call` :41-93: customer by `(tenant, phone)` :49-52; **direct DB default read** `agent_configs_repository.get_default_agent_config(connection, tenant_id)` :54-55; `insert_call(... agent_config_id=...)` :63-72; race loser (`insert_call` returned None) re-reads the winner's row :73-76; `call.received` only for `direction == "inbound"` :78-92.
- `webhooks/repository.py:109-135` `insert_call ... ON CONFLICT (provider_call_id) DO NOTHING RETURNING *`.

## Live lookup + cache
- `webhooks/live_lookup.py:42-56` `load_default_config(connection, tenant_id)`: cache present → `cache.get_default_config` (:44-47); cache absent → `repository.get_default_agent_config(connection, ...)` (:48-51); otherwise warning log + `dict(FALLBACK_AGENT_CONFIG)` (:53-56). Note: cache present and returns None → fallback, no extra DB read.
- `agent_configs/cache.py:50-58` `get_default_config(tenant_id)`: fresh entry → value; miss/expired → DB read `repository.get_default_agent_config(self.database, ...)` and store (including None, :14-15 "we also cache nothing found"). `:60-68` `get_config(tenant_id, agent_config_id)` tenant-scoped by-id read, None for another tenant's id. TTL `config_cache_seconds` (`shared/config.py:89`), built in `api_service/main.py:67`.
- `agent_configs/repository.py:120-125` `get_agent_config(connection, tenant_id, id)`; `:128-133` `get_default_agent_config` (`WHERE tenant_id=$1 AND is_default LIMIT 1`; one default per tenant by `003_agent_configs_campaigns.sql:62-63`).
- `agent_configs/fallback.py:9-21` `FALLBACK_AGENT_CONFIG` with `"id": None`, name "Default Support Agent", all tools.
- Route: `webhooks/routes.py:41-52` builds `VapiWebhookHandler(database, settings, tool_gateway, agent_config_cache)` with `request.app.state.agent_config_cache` (None when not wired); `UnknownTenantError` → 403 :50-52.

## Authorizer (reader of the stored id)
- `tools/gateway.py:116-117` → `ToolAuthorizer.authorize(tenant_id, call.agent_config_id, tool_name)` `tools/authorization.py:96-`; `load_enabled_tools` :84-94 → `tools/repository.py:104-127` `get_enabled_tools`: id given and row found → that config's tools; id NULL or not found → tenant's DB default; no default → `ALL_TOOL_NAMES` (authorization.py:92-93).
- Consequence: with a stored NULL id the authorizer reads the tenant's DB default, while a cached "no default" made the assistant the fallback. That residual case sits in `tools/repository.py`, owned by T03 in wave 1 (workflow.md File ownership), not T01.

## Reference + test patterns
- HTTP/feature reference: `services/api_service/tool_permissions/` (thin routes → service → repository).
- Postgres tests skip pattern: `tests/test_tenant_isolation.py:32-60` (`asyncpg.connect` with timeout, `pytest.skip` in fixture).
- Fake cache pattern: `tests/test_agent_config_cache.py:19-40` (FakeClock, FakeConfigDatabase with `fetchrow`).
- Tenant / line tables: `tenants` (`002_multi_tenancy.sql:18-28`, `slug` UNIQUE, `status` default 'active'); `tenant_phone_numbers` (`:68-75`, `phone_number` UNIQUE, `provider_phone_number_id` UNIQUE). Demo configs are seeded by `scripts/seed_data.py`, not by a migration, so tests create their own tenant + configs.
- Inbox: `webhooks/inbox.py:22-40` `save_to_inbox`; key built by `normalizer.build_dedupe_key` (T03 changes its format in the same wave → T01 tests find inbox rows by `raw_payload->'message'->'call'->>'id'`, not by key).

## Contract text today
- `docs/CONTRACTS.md:184` assistant-request row: "`{"assistant": build_assistant(...)}` from the tenant's active default config (cached)". `docs/ARCHITECTURE_REVIEW.md:676-682` G2 text and fix.
