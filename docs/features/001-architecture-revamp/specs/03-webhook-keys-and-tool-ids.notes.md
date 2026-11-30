# Notes — Spec 03 webhook keys and per-tenant tool ids (T03, P13, P16)

Facts from `feat/workflow-alignment` @ e71dc9b. Every line was opened and checked.

## Normalizer
- `services/api_service/webhooks/normalizer.py:14` `INBOUND_CALL_TYPE = "inboundPhoneCall"`; `:62-75` `read_call_info`; `:69` `direction="inbound" if call.get("type") == INBOUND_CALL_TYPE else "outbound"` → `webCall`, missing and unknown types become `outbound` (F28, `docs/ARCHITECTURE_REVIEW.md:393-395`).
- `:85-88` `build_dedupe_key(message)` = `f"{call_id}:{type}:{status or ''}:{timestamp}"`; a missing timestamp gives `...:None`, so later messages of the same type/status are dropped as duplicates; a retry with a new timestamp passes the inbox (F28 "How it fails").
- `:91-100` `build_call_event_key` = `call-event:{call_id}:{event_type}`; docstring :95-96 explains the webhook key "contains the timestamp" — becomes stale.
- Callers of `build_dedupe_key`: `webhooks/handlers.py:154` (assistant-request), `:180` (transfer-destination-request), `:201` (call envelope: status-update, end-of-call-report, others). Tool calls use `tool_envelope.build_tool_dedupe_key` = `{provider_call_id}:tool:{tool_call_id}` (`tool_envelope.py:13-15`), unchanged.
- Inbox uniqueness: `webhooks/repository.py:160-181` `insert_inbox_event ... ON CONFLICT (provider, provider_event_key) DO NOTHING`; `webhooks/inbox.py:22-40` `save_to_inbox` returns False for a duplicate; call envelope returns `{"ok": true}` without processing (`handlers.py:203-208`).
- Who reads `call_info.direction`: only `call_resolver._create_call` (`call_resolver.py:67` insert, `:78` `call.received` for inbound). Existing rows are returned unchanged (`call_resolver.py:29-36`), so a stored direction never changes. `calls.direction TEXT NOT NULL` (`001_initial_schema.sql:87`).
- A new row is created only when no row was found by provider call id or `metadata.call_id`, i.e. the tenant came from the dialled tenant line (`tenant_resolver.py:80-111`, step 3).
- `tests/test_tenant_resolver.py:57-64` asserts `outboundPhoneCall` → `outbound` (must keep passing).

## Message identity available (what can replace the timestamp)
- Contract `docs/CONTRACTS.md:176-189`: `message.type`, `message.call.id`, `status` (status-update), `destination?`, `endedReason?`; end-of-call-report fields; no message id field. Dedupe line :189.
- Simulator `services/voice_simulator/webhook_client.py:46-51` builds `{"type", "timestamp": ms, "call", **extra}` ONCE per send and retries the same body (:43-45, :55-85). Header docstring :5 says the api de-dupes by "call id + type + timestamp" (not owned by T03).
- Simulator `call_session.py:61-77` `to_vapi_call` → `{"id", "type", "customer", "metadata", "phoneNumber"?, "phoneNumberId"?}`; `call_type` is `inboundPhoneCall` or `outboundPhoneCall`.
- Status-update handling `webhooks/call_envelope.py:156-181`: ringing (idempotent UPDATE), in-progress / ended (once per call via `call-event` marker, :190-200), forwarding (`complete_transfer`, no-op without an open transfer). Unknown statuses: nothing.
- Duplicate `transfer-destination-request` is answered read-only from the open transfer or the default destination (`live_lookup.py:72-100`, `transfers/service.py:212-223`).
- End-of-call report: one per call, `call_reports UNIQUE (tenant_id, call_id)` (`015_post_call_processing.sql:14-27`).

## Tool-call id uniqueness
- `tool_invocations.provider_tool_call_id TEXT NOT NULL UNIQUE` (`001_initial_schema.sql:124`) → constraint name `tool_invocations_provider_tool_call_id_key` (Postgres default `<table>_<column>_key`). `tenant_id` NOT NULL since `002_multi_tenancy.sql:107-118`. Non-unique index `idx_tool_invocations_tenant_provider_id (tenant_id, provider_tool_call_id)` (`004_rag_tools.sql:84-86`).
- `tools/repository.py:19-40` `insert_tool_invocation ... ON CONFLICT (provider_tool_call_id) DO NOTHING RETURNING id` (None = duplicate). `:82-89` `get_tool_invocation_by_provider_id(database, tenant_id, id)` tenant-scoped.
- Gateway `tools/gateway.py:107-112`: insert returned None → `stored_response(provider_tool_call_id, tenant_id)` (:158-169) reads the tenant's row; no row → "This tool call is still being processed". So today tenant B reusing tenant A's id gets that error forever.
- `call_transfers.provider_tool_call_id TEXT UNIQUE` (`009_transfers.sql:52`, nullable) → `call_transfers_provider_tool_call_id_key`; plus `idx_call_transfers_one_open (call_id) WHERE status='requested'` (`009_transfers.sql:60-61`). `tenant_id NOT NULL` (:43).
- `transfers/repository.py:67-74` `find_transfer_by_tool_call` tenant-scoped; `:88-115` `insert_transfer ... ON CONFLICT DO NOTHING` (no target: also catches the one-open-per-call index). `transfers/service.py:60-103` `request_transfer`: insert None → `_find_race_winner` → `RuntimeError` when no row of this tenant exists (:117-126). Today: tenant B with A's tool-call id → RuntimeError.
- Transfer destinations seeded for both demo tenants (`009_transfers.sql:33-35`, one active default per tenant).
- `transfer_to_human.py:28-39` passes the tool invocation's `provider_tool_call_id` as the transfer key.

## Migration rules / runner
- `.claude/rules/migrations.md`: new file only, reserve row first, unique constraints start with `tenant_id`, guards `IF NOT EXISTS`, nothing data-destroying.
- `shared/database/migrate.py:22-47`: each file runs once inside a transaction, recorded in `schema_migrations(file_name)`.
- Reference migration: `db/migrations/015_post_call_processing.sql`. Reserved list `docs/CONTRACTS.md:51-69` (last row 015).
- `002_multi_tenancy.sql:135-139` precedent: DROP global UNIQUE, ADD tenant-scoped UNIQUE.

## Repo check
- `.claude/scripts/repo-checks.sh` fails `migration-edited` for any modified file under `db/migrations` — only a new file.
