# Context — 001-architecture-revamp

Facts from the code on `feat/workflow-alignment` @ e71dc9b. Paths are relative to the repo root.

## api_service · webhooks (P1, P13)
- Today: `webhooks/handlers.py:147` `_handle_assistant_request` opens one transaction (:149): `_resolve_tenant` :150, `_save_to_inbox(conn, normalizer.build_dedupe_key(message), ...)` :153, `get_or_create_call(...)` :157, `live_lookup.find_customer_name` :158; commit after :160. Only then (:163) `live_lookup.load_default_config(self.database, tenant_id)` and `build_assistant(...)` :164-169.
- `webhooks/call_resolver.py:20` `get_or_create_call(connection, resolution, call_info, source_service) -> dict`; `_create_call` :41 picks `agent_config_id` with a direct DB read `agent_configs_repository.get_default_agent_config` :54-55 (not the cache); `insert_call` :63-72; `call.received` only for inbound :78-92.
- `webhooks/live_lookup.py:42` `load_default_config(connection, tenant_id) -> dict`: cache `get_default_config` :44-47, DB when no cache :48-51, else `dict(FALLBACK_AGENT_CONFIG)` :56 (`agent_configs/fallback.py:9-21`, `"id": None`).
- `agent_configs/cache.py:50` `get_default_config(tenant_id) -> dict|None`, TTL `config_cache_seconds=30.0` (`shared/config.py:89`); built at `api_service/main.py:67`.
- Authorizer reads the call row's config: `tools/gateway.py:116-117` → `tools/authorization.py:82` → `tools/repository.py:106-128` `get_enabled_tools` (direct DB; falls back to the tenant default when the id has no row).
- Changes: P1 load config first (cache), pass its id into `get_or_create_call`; DB fallback only when the cache has no default; fallback config keeps `agent_config_id` NULL.
- Normalizer: `webhooks/normalizer.py:69` `direction="inbound" if type == "inboundPhoneCall" else "outbound"` (web calls / None become outbound). `build_dedupe_key` :85-88 = `f"{call_id}:{type}:{status or ''}:{timestamp}"` (raw timestamp, "None" when absent). `build_call_event_key` :91-100 = `call-event:{call_id}:{event_type}` (also built in dispatcher SQL). P13 changes both.
- Reference: `services/api_service/tool_permissions/` (HTTP feature), `campaigns/service.py` (route + event).

## api_service · tools (P7, P16)
- `tool_invocations.provider_tool_call_id TEXT NOT NULL UNIQUE` global (`db/migrations/001_initial_schema.sql:124`); non-unique `(tenant_id, provider_tool_call_id)` index `004_rag_tools.sql:85-86`. `tools/repository.py:19-40` `insert_tool_invocation ... ON CONFLICT (provider_tool_call_id) DO NOTHING`. Same global UNIQUE on `call_transfers.provider_tool_call_id` (`009_transfers.sql:52`, `transfers/repository.py:71,154`).
- Tool catalog: `shared/voice/tool_catalog.py:11-87` `TOOL_DEFINITIONS` (9 tools), `ALL_TOOL_NAMES` :89. `tools/registry.py:22-33` `TOOL_CLASSES`; `create_tool_registry()` :53-66 fails on catalog/implementation drift. Permissions: `tenant_tool_permissions` seeded only in `004_rag_tools.sql:60-75` for the two demo tenants (fail closed otherwise).
- CRM today: `tools/get_customer_profile.py:7` (local `customers`), `tools/lookup_commerce_customer.py:24` (`CommerceProvider.find_customer_by_phone`). Reference commerce tool base: `tools/commerce_tool_support.py:23-36`.

## api_service · agent configs (P5)
- `agent_configs` columns (001:25-36, 002, 003:20): name, system_prompt, first_message, voice_id, llm_model, enabled_tools, is_default, version; `agent_config_versions` (003:22-37) snapshots the same fields.
- `agent_configs/schemas.py:11-64` (Create/Update/Out/VersionOut), `service.py`, `repository.py:19-143`.
- `shared/voice/assistant_builder.py:55` `"provider": "openai"` and `:62` `"voice": {"provider": "vapi", ...}` hard-coded; signature `build_assistant(agent_config, server_url, webhook_secret, customer_name=None, call_reason=None)` :34.

## shared · config, events, security (P10, P11)
- `shared/config.py`: `change-me` defaults `admin_api_key` :34, `vapi_webhook_secret` :35, `internal_api_token` :76, `commerce_webhook_secret` :94, `payment_webhook_secret` :98, `jwt_secret` :155. No environment field, no validator; `get_settings()` `@lru_cache` :168-171. Start-up: `shared/worker_runner.py:93`, `api_service/main.py:56,81`. `.env.example:7-56` holds the same six.
- Dead letters: `shared/events/base_consumer.py:286-304` `_dead_letter` stores `event.model_dump(mode="json")` raw; `services/outbox_relay/repository.py:68` `insert_dead_letter` copies the envelope raw. `shared/security/redaction.py:82` `mask_pii(data)` (recursive: cards, e-mails, phones, names) + `:47` `redact_secrets`; used by `audit_writer/repository.py:31`.
- Consumer transaction: `base_consumer.py:257-272` `_handle_once` opens the transaction, claims `processed_events`, calls `handle_event`. Retries `consumer_max_retries=3`. Everything a handler does is inside that one transaction.

## call_dispatcher + call_lifecycle (P2, P3, P4, P12)
- `call_dispatcher/reconciliation.py:169-209` `reconcile_calls`: one transaction, `fail_calls_missing_webhooks` (facade `repository.py:196-206` → `call_repository.py:6-75`), emits `call.failed {reason: "missed_webhook_timeout", call_job_id, provider_call_id}` :192-203. Docstring :176-177: provider check "could be added here".
- SQL branches: A `queued|ringing` no markers, > `missed_webhook_minutes` (10); B `queued|ringing|in_progress` no ended marker, > `max(60, missed)`; C `ended` > missed. Skips calls with a `call_reports` row; sets `status='failed'` (the "already reported" marker). `forwarding` in no branch (G4).
- `call_lifecycle/consumer.py:81-89` handlers: received, started, ended, report.received, failed, transfer_requested, transferred. `handle_call_ended` :123-140 does not finalize. `handle_call_report_received` :142-176 ignores the report when `should_finalize` is False (`outcome.py:55-68`: finalized → False; failed → only `call.failed`). Duration comes from the report payload only (:155).
- `outcome.py:33-52` `decide_call_outcome(ended_reason, duration_seconds)`; `finalizer.py:38-85` `finalize(event, connection, call, outcome, ended_reason, mark_job_completed=True)`, payload customer_id, call_job_id, direction, outcome, duration_seconds, ended_reason, summary, tool_call_count. `call_status.py:24-48` order queued<ringing<in_progress<forwarding<ended<finalized|failed.
- `usage_metering/consumer.py:80-131`: skips `call.finalized` with duration 0; `voice:<call_id>` unique, second finalize = duplicate, no event.
- Voice provider: `voice_providers/base.py:46-57` only `start_outbound_call`, `find_call_by_idempotency_key`; `ProviderCall(provider_call_id, status, metadata)` :38-43. Simulator `simulator_provider.py:27-55`, Vapi `vapi_provider.py:28-64`, factory :13-24. Simulator routes `voice_simulator/routes.py:54-126` have no `GET /calls/{id}`; `call_registry.py:16-54` `get(provider_call_id)` exists; status values queued, ringing, in-progress, forwarding, ended (`call_session.py:39-40`).
- Stuck jobs: `reconciliation.py:140-164` `recover_stuck_jobs` → `call_job_repository.py:113-136` `reset_stuck_claimed_jobs` (claimed → pending, no counter, no cap; emits `call_job.failed` with `will_retry: True` always). `max_call_attempts=3`, `stuck_job_minutes=5` (`shared/config.py:59-60`).
- Reference: `services/usage_metering/consumer.py` (consumer), `services/scheduler/jobs/sweep_stuck_tools.py` (job).

## post_call_processor (P7, P8, P9)
- `consumer.py:37` interested `call.finalized`, `call.transfer_requested`; `:61-71` handle → `processor.process` or `handoff.send_handoff_heads_up`.
- `processor.py:93-141` inside the consumer transaction: `lock_finished_call` :95 (FOR UPDATE), skip if `post_processed_at` :99-104, `store_artifacts` :114 (storage put + recording HTTP download), `analyzer.analyze` :117, `book_callback_if_needed` :119-124, `save_post_call_conclusions` :125-132, `update_crm` :134 (HTTP PUT, `CrmUnavailableError` not caught), notifications :137 (outbox only), `call.post_processed` :141.
- `analysis/base.py:63-68` `CallAnalyzer.analyze(facts: CallFacts) -> CallAnalysis`; `analysis/factory.py:14-17` `SUPPORTED_CALL_ANALYZERS=("keyword",)`, setting `call_analyzer_provider` (`shared/config.py:147`).
- `crm/base.py:14-33` `CrmUnavailableError`, `CallOutcomeRecord`, `CrmUpdater.record_call_outcome(tenant_id, store_id, record) -> bool`; `crm/mock_http_updater.py:57,73` `PUT /stores/{store}/call-outcomes/{call_id}`, `Idempotency-Key: crm:{call_id}`, 5 s; `crm/factory.py:21` (`mock_http|memory|disabled`, `crm_base_url`).
- `artifacts/archiver.py:85,117,162` (idempotent per `(call_id, kind)`, `artifact.stored` only when new); `repository.py:150` `insert_call_artifact ... ON CONFLICT (call_id, kind) DO NOTHING`.
- commerce-mock CRM-ish routes: `GET /stores/{s}/customers?phone=` :123, `PUT /stores/{s}/call-outcomes/{call_id}` :148, `GET /stores/{s}/call-outcomes?phone=` :163.
- No LLM client exists anywhere; HTTP adapter reference `shared/embeddings/openai_provider.py:53-163` (timeouts, backoff, auth errors). Provider reference `shared/commerce/` (base, factory, in_memory, mock_http).

## notification_service (P6)
- `consumer.py:78-144`: `create_pending_notification` (`ON CONFLICT (source_event_id) DO NOTHING`) → `deliver_with_retries` (`delivery.py:52`, never raises, 3 attempts, 20 s) INSIDE the transaction → `_record_success` / `_record_failure` + `notification.sent|failed`. `notifications` table 001:244 (+002 tenant_id, +011 template/source_event_type).

## scheduler (P12, P15)
- `scheduler/jobs/registry.py:31-69` registers recover_stuck_jobs / reconcile_dials / reconcile_calls (HTTP, 60 s), sweeps, retention, billing, stream jobs. `jobs/retention_cleanup.py:36-89` deletes rows only; `scheduler/repository.py:250-255` `DELETE FROM call_artifacts WHERE tenant_id=$1 AND created_at < ...`. `shared/storage/base.py:46-60` already has `delete_object(key)` (missing = not an error) in all providers; nothing calls it.

## demo + tests (P17)
- `scripts/demo_call.py:167-315` checks transfer, campaign, commerce, tenant isolation, recording artifact, no-answer redials, billing; none for post-call, CRM, notifications, missing report. `tests/integration/`: gcs, pubsub, redis retries, stripe-mock.

## Main path after the change
```mermaid
flowchart LR
  V[Vapi assistant-request] --> T[resolve tenant 4] --> C[load config via cache 5] --> R[inbox + calls row + call.received 6-7] --> A[assistant to Vapi 8]
  E[call.ended] --> L[lifecycle ENDED]
  L -->|report arrives| F[finalize from report]
  L -->|report missing: reconcile + provider poll| M[call.report.missing] --> F2[finalize from ended facts]
  F & F2 --> CF[call.finalized] --> PC[post-call: DB only] --> PA[post_call.artifacts_requested] & PN[post_call.analysis_requested]
  PN -->|prepare: analyzer outside tx| CON[conclusions + notifications + post_call.crm_update_requested]
  CON -->|prepare: CrmProvider outside tx| CRM[crm recorded]
  LR2[late report] --> ENR[call.report.enriched] --> PA
```
