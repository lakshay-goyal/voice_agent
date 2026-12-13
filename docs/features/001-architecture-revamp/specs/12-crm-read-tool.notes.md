# Notes — T12 In-call CRM read tool (explore findings)

All paths repo-relative; lines verified on `feat/workflow-alignment` (e71dc9b). T12's worktree bases on the wave-1
integration branch where T06 (`shared/crm/*`) and T03 (`tools/repository.py`, migration 016) are merged.

## Reference tool (model for the new file)
- `services/api_service/tools/lookup_commerce_customer.py:24-51` `LookupCommerceCustomerTool(CommerceTool)`: no customer → `{"found": False, ...}` :30-31; phone via `find_customer_phone(context.database, context.tenant_id, context.customer_id)` :33; store via `self.store_id_for(context)` :37; span `tool.lookup_commerce_customer` + `tenant_id` attribute :41-42; `CommerceUnavailableError` → found False + message :47-48 (outage reported as a succeeded tool call).
- `services/api_service/tools/commerce_tool_support.py:23-36` `CommerceTool`: provider injected in `__init__` (tests) or built lazily with `create_commerce_provider(context.settings)` :30-33; `store_id_for` → `find_store_id_for_tenant` :35-36.
- `shared/commerce/store_lookup.py:22-36` `find_store_id_for_tenant(db, tenant_id)` → `tenant_integrations.external_account_id WHERE tenant_id=$1 AND provider='commerce'`; `:39-47` `find_customer_phone(db, tenant_id, customer_id)` → `customers.phone_number WHERE id=$1 AND tenant_id=$2`. Both accept `Database` or a connection (`fetchval`).
- `services/api_service/tools/base_tool.py:18-31` `ToolContext(database, settings, tenant_id, call_id, customer_id, agent_config_id, correlation_id, tool_invocation_id)`; no `customer_phone` field. `:34-35` `ToolArgumentError(ValueError)`.

## Gateway (how errors become `tool.failed`)
- `services/api_service/tools/gateway.py:43` `TOOL_TIMEOUT_SECONDS = 8.0`; `:183-192` context built from OUR calls row (`tenant_id`, `customer_id`, `agent_config_id`).
- `:193-197` `asyncio.wait_for(tool.run(...), timeout=8)` → `succeeded`; `:198-201` `asyncio.TimeoutError` → `timed_out`, message "Tool timed out after 8 seconds"; `:202-204` `ValueError` → `failed`, `str(error)` returned to the provider ("safe to show to the agent"); `:205-210` any other exception → `logger.exception` + "The tool failed because of an internal error".
- `:151-156` error message → `_save_failed` → row `failed` + `tool.failed {tool_name, error, duration_ms}` (`:274-298`) → `error_response` `{"toolCallId", "error"}` (`:72-73`). Success → `{"toolCallId", "result": json.dumps(result)}` (`:67-69`).
- Authorization `:115-135`: denied → row failed with `not_authorized` + `tool.failed`, response `error: "not_authorized"`. No event-bus wait anywhere (golden rule 9, `docs/CONTRACTS.md:39`).
- `services/api_service/tools/authorization.py:60-66` decision order: no permission row → `no_tenant_permission`; `allowed=false` → `tenant_denied`; not in enabled tools → `not_enabled_for_agent`. `:82-92` enabled tools = call's config, else tenant default config, else (no config at all) `ALL_TOOL_NAMES`.

## Catalog + registry
- `shared/voice/tool_catalog.py:11-87` `TOOL_DEFINITIONS` (9 tools; dict order = default assistant order); `:83-86` `lookup_commerce_customer` is last with `{"type":"object","properties":{}}`; `:89` `ALL_TOOL_NAMES = list(TOOL_DEFINITIONS.keys())`.
- `services/api_service/tools/registry.py:22-33` `TOOL_CLASSES`; `:53-66` `create_tool_registry()` instantiates every class with no arguments and raises `ValueError` on catalog/implementation drift.
- `tests/test_voice_tool_catalog.py:20-94` snapshot `EXPECTED_TOOL_DEFINITIONS` asserted equal to the catalog (`:97-100`) and registry names == catalog order (`:103-108`) → the snapshot must gain the new entry or the suite fails.
- `shared/voice/assistant_builder.py:18-31` `build_tool_list` advertises only names present in `enabled_tools` (unknown names skipped).

## enabled_tools / ALL_TOOL_NAMES interaction (effect of adding a 10th tool)
- `services/api_service/agent_configs/schemas.py:19` create default `enabled_tools = list(ALL_TOOL_NAMES)` → configs created without an explicit list include the new tool.
- `services/api_service/agent_configs/fallback.py:20` built-in fallback config enables `list(ALL_TOOL_NAMES)` → advertised; `authorization.py:90-91` accepts it for tenants with no config.
- Stored configs keep their JSONB list (`db/migrations/001_initial_schema.sql:32`). Demo seed configs use a hard-coded `ALL_NINE_TOOLS` (`scripts/seed_data.py:36-46`, used `:65`, `:131`) and `create_or_find` reuses an existing config by name (`:205-217`, `ensure_default_agent_config` `:220-226`) → demo default configs do NOT advertise or allow the new tool (`not_enabled_for_agent`) until edited. `scripts/seed_data.py` is owned by no task.
- `services/api_service/tool_permissions/service.py:34-41` lists every catalog tool (missing row → `allowed: False`); `:46-47` rejects names not in the catalog → after T12 tenants can switch the tool on/off through the existing API.

## Permissions (fail closed)
- `db/migrations/004_rag_tools.sql:52-58` `tenant_tool_permissions(tenant_id, tool_name, allowed DEFAULT false, PK(tenant_id, tool_name))`; seed `:60-75` = `INSERT ... SELECT tenant.id, tool, true FROM tenants CROSS JOIN (VALUES ...) WHERE tenant.id IN (demo ids) ON CONFLICT (tenant_id, tool_name) DO NOTHING`.
- Demo tenant ids `docs/CONTRACTS.md:46-49`; stores `acme-store` / `globex-store` (`db/migrations/002_multi_tenancy.sql:95-99`).
- Migration rules `.claude/rules/migrations.md`; next free numbers reserved in contracts.md (021 = T12).

## CRM provider (T06, merged before T12)
- `specs/06-crm-provider.md` Contracts: `CrmProvider.find_contact(tenant_id: UUID, store_id: str, phone: str) -> CrmContact | None`; `CrmContact(external_id, name, email, tags: tuple, last_outcome)`; `CrmUnavailableError`; `create_crm_provider(settings)` (`crm_provider` mock_http | memory | disabled); `InMemoryCrmProvider.add_contact(store_id, phone, contact)` + `unavailable` flag; `MockHttpCrmProvider(base_url, ..., transport=...)`; blank phone/store → `None` without I/O; read timeout 3 s per httpx phase, two sequential GETs, no total deadline (T06 Q4: "T12 may wrap the call").
- Commerce-mock Alice: `services/commerce_mock/store_data.py:55-58` `Alice Johnson`, `+15550000001`, `alice@example.com`, `gold` in `acme-store`.

## Redaction
- `shared/security/redaction.py:23` `EMAIL_PATTERN`; `:66-72` `mask_pii_text` → `alice@example.com` → `a***@example.com`. A string that does not match the pattern is returned UNCHANGED → a malformed e-mail would leak if passed through blindly.

## Settings / compose
- `shared/config.py:150-152` `crm_provider="mock_http"`, `crm_base_url="http://localhost:8130"`.
- `docker-compose.yml:168-173` `api` service env has NO `CRM_BASE_URL` (only post-call-processor sets it, `:307`); common env sets `COMMERCE_BASE_URL` only (`:27`). In compose the api's CRM reads would go to `localhost:8130` inside the container → connection refused → CRM unavailable path. `docker-compose.yml` is owned by no task.

## CONTRACTS.md anchors (append-only)
- Migrations table `docs/CONTRACTS.md:51-69` (last row 015). Tool names line `:168`. `tool.failed` row `:94`. Shared interfaces table `:142-155`.

## Tests to model on
- `tests/test_commerce_provider.py:143-170` `FakeDatabase.fetchval` (answers `tenant_integrations` lookup and `(tenant_id, customer_id)` phone lookup) + `make_context`; `:206-217` tool test ignoring a `phone` argument.
- `tests/test_tenant_isolation.py:32-63` Postgres readiness check + `pytest.skip` fixture pattern; `TELEMETRY_ENABLED` set before imports.
