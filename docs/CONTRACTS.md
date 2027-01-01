# Contracts between services

Every service reads this file. If you change a contract, change it here first.
Source of truth for the architecture: `Untitled-2026-09-14-2344.excalidraw.svg`
("AI Commerce Agent Platform — Event-driven HLD"). Review + traceability: `docs/ARCHITECTURE_REVIEW.md`.

## Services and ports

Every python worker also serves `GET /health/live` and `GET /health/ready` on port **8080 inside its container**
(`shared/worker_runner.py`), plus any extra routes the worker exposes as `http_router`.

| Service | Folder | Ports | Diagram box | Role |
|---|---|---|---|---|
| api | services/api_service | 8010 (HTTP, /metrics) | Application API, Webhook/Event Normalizer, Secure Tool Gateway, Agent Configuration, Business dashboard | Tenant-authenticated REST API, dashboard UI, Vapi/commerce/payment/alert webhook ingress, live tool gateway |
| outbox-relay | services/outbox_relay | 9101 metrics | Event Processing (outbox relay) | Publishes `outbox_events` to Redis stream `domain-events`; quarantines poison rows |
| call-dispatcher | services/call_dispatcher | 9102 metrics, 8080 HTTP | Call Dispatcher | `POST /tasks/dial-call-job` (from task-queue): eligibility + atomic claim + dial. `POST /jobs/reconcile-dials`, `POST /jobs/recover-stuck-jobs`, `POST /jobs/reconcile-calls` (from scheduler) |
| call-lifecycle | services/call_lifecycle | 9103 metrics | Call Lifecycle Manager | Sole live-status writer; finalizes report or call.report.missing from ended facts, late report emits call.report.enriched without rebilling |
| post-call-processor | services/post_call_processor | 9112 metrics | Post-call processing | Database-only call.finalized fan-out; separate artifact, analysis and CRM follow-up events prepare I/O outside transactions; call.report.enriched adds missing artifacts/provider summary |
| usage-metering | services/usage_metering | 9104 metrics | Usage Metering | Consumer: rates unique billable units with tenant rate card, emits `usage.recorded` |
| notification | services/notification_service | 9105 metrics | Notification Module + Email/SMS provider | Consumer: sends email/SMS summaries and alerts |
| audit-writer | services/audit_writer | 9106 metrics | Audit Log Writer | Terminal consumer: every event to `audit_log` (PII masked). Emits NO events |
| task-queue | services/task_queue | 9107 metrics | Cloud Tasks | Consumer of `call_job.scheduled/deferred/failed(will_retry)`: enqueues delayed commands (Redis sorted set) and delivers them by HTTP to the dispatcher with retries |
| scheduler | services/scheduler | 9108 metrics, host 8120 -> 8080 | Cloud Scheduler | Named cron jobs; each runs on a timer and via `POST /jobs/{job_name}/run` |
| workflow-engine | services/workflow_engine | 9109 metrics | Event Processing (workflow handlers) | Consumer: `commerce.*` -> call jobs; `campaign.created` -> call jobs + `campaign.launched`; `payment.failed` -> notification |
| billing | services/billing | 9110 metrics, 8080 HTTP | Billing + Payment provider | Consumer of **only** `usage.recorded`; `POST /jobs/close-billing-period`, `POST /jobs/reconcile-payments` |
| event-telemetry | services/event_telemetry | 9111 metrics | Observability (event telemetry) | Terminal consumer: counts every event in Prometheus. No DB business writes, no events |
| commerce-mock | services/commerce_mock | 8130 (HTTP, /metrics) | Commerce / CRM APIs | Fake store: orders/products/customers API + sends signed commerce webhooks to api |
| voice-simulator | services/voice_simulator | 8100 (HTTP, /metrics) | Vapi Voice Runtime | Fake Vapi: plays calls, sends Vapi-shaped webhooks to api |
| object-storage | (image chrislusf/seaweedfs) | 9010 (S3 API) | Cloud Storage | S3-compatible object storage (SeaweedFS; `minio_provider.py` is a generic S3 client, so MinIO/S3 also work) |
| prometheus / alertmanager / grafana / jaeger | infra/ | 9090 / 9093 / 3030 / 16686 | Observability | Metrics + alert rules / alert routing / dashboards / traces |

## Golden rules

1. Business change + event go in ONE transaction: `async with database.transaction() as conn:` then `await save_event_to_outbox(conn, event)`. Never publish to Redis from business code (only outbox-relay publishes).
2. **Every event has `tenant_id`.** `save_event_to_outbox` raises `MissingTenantError` otherwise. Follow-ups via `event.create_follow_up(...)` copy it.
3. **Every table row has `tenant_id`, every query filters by it.** The tenant is resolved from TRUSTED data only: tenant API key, `tenant_phone_numbers`, our own `calls` row, `tenant_integrations`. Never from a body field the caller controls.
4. Consumers subclass `shared.events.BaseEventConsumer`; legacy handlers write `handle_event(event, connection)`. Network work uses `prepare(event)` outside the transaction, then `handle_prepared(event, connection, prepared)` writes business state and outbox using that connection.
5. Workers start through `shared.worker_runner.run_worker(factory)`. Optional `worker.http_router` (FastAPI `APIRouter`) is served on port 8080. Internal routes require header `X-Internal-Token: <INTERNAL_API_TOKEN>` (use `shared/security/internal_auth.py::require_internal_token`).
6. Swappable external systems: interface in `base.py`, implementations next to it, `factory.py` with `create_<thing>(settings)`; always a fake/local implementation.
7. Schema changes only in NEW migration files. Numbers are reserved per feature (see "Migrations").
8. Logs: `get_logger(__name__)`, `extra={...}`. Never log secrets, API keys or raw phone numbers/emails.
9. The live path (Vapi webhooks + tool calls) never waits for the event bus, billing or notification delivery.

## Tenants

Fixed demo tenants (`shared/tenancy.py`): acme `00000000-0000-0000-0000-000000000001` (owns all pre-tenancy rows),
globex `00000000-0000-0000-0000-000000000002`. Dev API keys: `acme-dev-key`, `globex-dev-key` (only SHA-256 stored).
Tenant lines: acme `+15550000001` (`sim-phone-acme`), globex `+15550000002` (`sim-phone-globex`).
Integrations: commerce store `acme-store` / `globex-store`, payment account `acct_acme` / `acct_globex`.
The live `ask_shopify_store` tool reads the tenant's `shopify_ask` integration. Its external account ID is the Shopify `*.myshopify.com` hostname. `SHOPIFY_ASK_PROFILE_URL` configures the public UCP agent profile used by the application. The tool sends a public store question, with no call or customer fields, to that shop's read-only `ask_business` capability and returns `{found, answer?, message?}`.

## Migrations (reserved numbers)

| File | Owner | Content |
|---|---|---|
| 001_initial_schema.sql | - | original (never edit) |
| 002_multi_tenancy.sql | foundation | tenants, tenant_api_keys, tenant_phone_numbers, tenant_integrations, tenant_id everywhere, customer consent/timezone, call_jobs idempotency_key + campaign_id |
| 003_agent_configs_campaigns.sql | api tenancy | agent config versions, tenant default config, campaigns + audience |
| 004_rag_tools.sql | tool gateway | `vector` extension, knowledge chunk embeddings, tenant_tool_permissions, tool side-effect idempotency |
| 005_commerce.sql | commerce | commerce webhook bookkeeping (if needed) |
| 006_dispatch.sql | dispatcher | dial attempts (idempotency key, `dialing` state), daily quota counters |
| 007_scheduler_reliability.sql | scheduler | scheduled_job_runs, outbox quarantine columns, retention bookkeeping |
| 008_billing.sql | billing | rate_cards, billing_line_items, invoices, payments |
| 009_transfers.sql | ingress | transfer_destinations (approved per tenant), call_transfers |
| 010_observability.sql | observability | (only if needed) |
| 011_storage_artifacts.sql | storage/lifecycle | call_artifacts / storage object references, notification channel extras |
| 012_embeddings_384.sql | embeddings | `knowledge_chunks.embedding` -> `vector(384)` + `embedding_model` column (chunks re-embedded at start-up) |
| 013_redials.sql | workflow-engine | `call_jobs.redial_of_job_id`, `call_jobs.redial_number` (no-answer redial chain) |
| 014_users.sql | api auth | `users` (email per tenant, scrypt `password_hash`, role owner/admin/viewer) |
| 015_post_call_processing.sql | api ingress / post-call-processor | `call_reports` (one end-of-call report per call, UNIQUE (tenant_id, call_id)); `calls.intent`, `calls.resolution_status`, `calls.post_processed_at`; index `(tenant_id, intent)` |
| 016_tenant_scoped_tool_call_ids.sql | 001 T03 | `tool_invocations` / `call_transfers`: `UNIQUE (tenant_id, provider_tool_call_id)` replaces global UNIQUE; only tool_invocations changes its conflict target |
| 017_report_timeouts.sql | call-dispatcher (001 T05) | calls.report_missing_at + partial index (tenant_id, status, updated_at) WHERE status IN (ended, forwarding) |
| 018_agent_config_providers.sql | 001 T08 | `agent_configs.llm_provider` (default openai), `voice_provider` (default vapi); nullable copies on `agent_config_versions` |
| 019_notification_delivery_state.sql | notification (001 T09) | notifications.sending_started_at, status CHECK (pending/sending/sent/failed/unknown), index (tenant_id, status, sending_started_at) |
| 021_crm_tool_permission.sql | tool gateway (001-architecture-revamp T12) | seed tenant_tool_permissions (demo tenants, 'lookup_crm_contact', true), ON CONFLICT DO NOTHING; every other tenant stays fail-closed |
| 022_call_job_recovery_resets.sql | dispatcher (001 T16) | call_jobs.recovery_resets INT NOT NULL DEFAULT 0 (+ CHECK >= 0) |
| 023_context_agent.sql | context agent (002) | knowledge category, customer_memories, customer_emails, tenants.memory_retention_days, six tool permissions for the demo tenants |
| 024_default_voice.sql | live path (002) | `agent_configs.voice_id` default `Elliot`; vapi rows with `jennifer` (not a Vapi voice) become `Elliot`; `agent_config_versions` history unchanged |
| 025_live_lookup_indexes.sql | context agent (002) | indexes for queries during a call: `tool_invocations (tenant_id, call_id)`, `customers (tenant_id, lower(trim(email)))`, `notifications (tenant_id, lower(trim(recipient)))` |

## Domain events (`shared/events/event_types.py`)

Envelope = `shared/events/domain_event.py::DomainEvent`, `schema_version` 2:
`event_id, tenant_id, call_id, tool_invocation_id, correlation_id, causation_id, event_type, occurred_at, schema_version, source_service, trace_context, payload`.
Version-1 envelopes (no tenant) are upgraded on read by `upgrade_envelope()` (tenant = acme). `call_id` is OUR `calls.id`.

| Event | Producer | Payload |
|---|---|---|
| `call.received` | api | `{provider_call_id, customer_phone, customer_id \| null, tenant_phone_number}` (inbound only) |
| `call.started` | api (status-update `in-progress`, at most once per call) | `{provider_call_id, direction, customer_id, customer_phone, started_at}` - `started_at` = webhook time; lifecycle sets status `in_progress` |
| `call.ended` | api (status-update ended) or call-dispatcher (provider poll); same once-per-call marker | `{provider_call_id, ended_reason, ended_at}`; lifecycle moves forward to ended |
| `call.report.received` | api (end-of-call-report, saved in `call_reports` in the same transaction; a second report for the same call emits nothing) | `{call_report_id, provider_call_id, ended_reason, started_at, ended_at, duration_seconds, summary, transcript, recording_url, messages: [{role, content, spoken_at}]}` - lifecycle finalizes the call |
| `call.failed` | dispatcher | `{reason, call_job_id, provider_call_id \| null}` |
| `call.transfer_requested` | api (tool / transfer-destination-request) | `{transfer_id, reason, customer_id, destination_id, destination_number}` |
| `call.transferred` | api (status-update `forwarding` / end-of-call-report) | `{transfer_id, destination_number, status: "forwarded"\|"failed", ended_reason}` - `forwarded` -> lifecycle sets status `forwarding` |
| `call_job.scheduled` | scheduling interface | `{call_job_id, customer_id, scheduled_at, reason, campaign_id \| null}` (call_id null) |
| `call_job.dialed` | dispatcher | `{call_job_id, provider_call_id, attempt}` |
| `call_job.failed` | dispatcher | `{call_job_id, error, attempt, will_retry, next_attempt_at \| null}` (a provider error whose outcome is unknown leaves the job in `dialing` for `reconcile-dials` instead) |
| `call_job.deferred` | dispatcher | `{call_job_id, reason: "outside_calling_hours"\|"daily_quota_reached"\|"concurrency_limit", next_attempt_at}` |
| `call_job.blocked` | dispatcher | `{call_job_id, customer_id, reason: "do_not_call"\|"no_consent"\|"tenant_suspended"}` |
| `call_job.reconciled` | dispatcher | `{call_job_id, outcome: "call_found"\|"redial_scheduled", provider_call_id \| null}` |
| `tool.requested` | api | `{tool_name, arguments, provider_tool_call_id}` (envelope.tool_invocation_id set) |
| `tool.succeeded` | api | `{tool_name, result, duration_ms}` |
| `tool.failed` | api / scheduler (stuck sweep) | `{tool_name, error, duration_ms}` (`error="not_authorized"` when denied) |
| `call.finalized` | call-lifecycle | `{customer_id, direction, outcome: "completed"\|"failed"\|"transferred", duration_seconds, ended_reason, summary, tool_call_count}`; `duration_seconds` 0 can also mean unknown (`calls.duration_seconds` is then NULL): never billed, logged as a warning |
| `call.post_processed` | post-call-processor | `{intent, resolution_status, summary, crm_update_requested: bool, notification_requested: bool, callback_call_job_id \| null}`; CRM requested means queued, not completed |
| `notification.requested` | post-call-processor / workflow-engine | `{channel: "email"\|"sms", recipient, subject, body, template}` |
| `notification.sent` / `notification.failed` | notification | `{notification_id, channel, recipient, error?}` |
| `usage.recorded` | usage-metering | `{usage_record_id, source_key, usage_type: "voice_seconds"\|"tool_call", quantity, unit, unit_cost, total_cost, currency, rate_card_id}` (rated; money/quantity as decimal STRINGS; only succeeded tools are billable) |
| `billing.usage.accrued` | billing | `{invoice_id, usage_record_id, source_key, usage_type, amount, currency, invoice_subtotal, period_start, period_end}` (money as decimal STRINGS; emitted once per line item, same transaction) |
| `config.created` / `config.updated` | api | `{agent_config_id, name, version, changed_fields}` |
| `config.activated` | api | `{agent_config_id, name, version}` |
| `campaign.created` | api | `{campaign_id, name, agent_config_id, start_at, reason, customer_ids: [..]}` |
| `campaign.launched` | workflow-engine | `{campaign_id, call_job_ids: [..], skipped_customer_ids: [..]}` |
| `commerce.order_delayed` | api (commerce webhook) | `{provider_event_id, store_id, order_id, customer_id \| null, customer_phone, details}` |
| `commerce.refund_requested` | api (commerce webhook) | same shape |
| `commerce.order_shipped` | api (commerce webhook) | same shape |
| `invoice.finalized` | billing | `{invoice_id, period_start, period_end, total_amount, currency, line_count}` |
| `payment.initiated` | billing | `{payment_id, invoice_id, amount, currency}` |
| `payment.succeeded` / `payment.failed` | billing / api (payment webhook) | `{payment_id, invoice_id, amount, currency, provider_payment_id, error?}` |
| `artifact.stored` | post-call-processor / api | `{artifact_id, kind: "transcript"\|"recording"\|"knowledge_document", storage_key, content_type, size_bytes}` |
| `alert.raised` | scheduler / call-dispatcher / api / notification (stuck-sending sweep) | `{alert_name, severity, message, details}` |
| `call.report.missing` | call-dispatcher | `{reason: "report_timeout", ended_at, started_at, ended_reason, call_job_id}`; nullable timestamps are ISO 8601; lifecycle finalizes from locked facts |
| `call.report.enriched` | call-lifecycle | `{call_report_id, previous_status: "finalized"\|"failed", summary_present: bool, recording_present: bool}`; follow-up of a late report |
| `email.received` | api (email webhook) | `{email_id, customer_id \| null, subject}` |

Failed call outcome: `ended_reason` in `{"customer-did-not-answer", "customer-busy", "voicemail", "error", "pipeline-error"}` or starts with `"error"` or `duration_seconds == 0` -> `"failed"`; an unknown duration (no usable `durationSeconds`, `startedAt`/`endedAt`) is `"completed"` when the call started or anything was said, otherwise `"failed"`; `"assistant-forwarded-call"` -> `"transferred"`; else `"completed"`.

### Who consumes what

| Consumer group | Event types |
|---|---|
| audit-writer | all (terminal) |
| event-telemetry | all (terminal, metrics only) |
| call-lifecycle | `call.received`, `call.started`, `call.ended`, `call.report.received`, `call.report.missing`, `call.failed`, `call.transfer_requested`, `call.transferred`; emits `call.finalized` once or `call.report.enriched` for a late report (no artifacts/notifications) |
| usage-metering | `call.finalized`, `tool.succeeded`, `tool.failed` |
| billing | `usage.recorded` **only** (emits `billing.usage.accrued`) |
| post-call-processor | `call.finalized` queues `post_call.artifacts_requested` + `post_call.analysis_requested`; artifact handler emits `artifact.stored`; analysis emits `call.post_processed`, notifications/callbacks and `post_call.crm_update_requested`; CRM handler marks sync; `call.report.enriched` adds missing artifacts/provider summary; `call.transfer_requested` plans live handoff heads-up |
| notification-service (compose service `notification`) | `notification.requested`, `alert.raised` (emits `notification.sent` / `notification.failed`) |
| workflow-engine | `commerce.*`, `campaign.created`, `payment.failed`, `call.finalized` (no-answer redial) |
| task-queue | `call_job.scheduled`, `call_job.deferred`, `call_job.failed` (only `will_retry=true`) |
| call-lifecycle (001 T05 addition) | also `call.report.missing`; also emits `call.report.enriched` |

## Call / job status values

`calls.status`: `queued -> ringing -> in_progress -> (forwarding) -> ended -> finalized`, or `failed`.
**Owner:** the call-lifecycle worker moves every status after `ringing` (`in_progress` on `call.started`, `forwarding` on `call.transferred` `forwarded`, `ended` on `call.ended`, `finalized` / `failed` when it finalizes). It locks the row and only moves FORWARD (`services/call_lifecycle/call_status.py::can_move_to`, order `queued < ringing < in_progress < forwarding < ended < finalized | failed`), so a duplicate or late event changes nothing. The API writes only `queued` (new row) and `ringing` (raw provider fact, only from `queued`, no event: it restarts the silent-call timeout). The dispatcher writes `ringing` when it dials and `failed` in the same transaction as `call.failed` (dial error / `reconcile_calls`).
The API sends `call.started` / `call.ended` at most once per call: besides the webhook's own inbox row it saves a marker inbox row `call-event:<calls.id>:<event type>`; a second status-update with another timestamp finds the marker and emits nothing. `reconcile_calls` reads these markers, so a call whose event the lifecycle has not processed yet is not failed as silent.
`ended` is set by `call.ended`; lifecycle finalizes from `call.report.received` or `call.report.missing` after `report_grace_minutes`, using ended facts when no report exists. A report without prior call.ended also counts as the end. A late report enriches a terminal call without a second call.finalized, voice charge or notification.
`failed` is set for silent ringing/in_progress/forwarding calls by reconciliation together with `call.failed`; lifecycle emits `call.finalized` exactly once. The dispatcher never fails an ended call: it emits `call.report.missing` for lifecycle finalization.
`calls.resolution_status` (set by post-call-processor): `resolved | unresolved | transferred | callback_scheduled | failed`.
`call_jobs.status`: `pending -> claimed -> dialing -> dialed -> completed`, or `failed` (after `max_call_attempts`), `blocked` (do-not-call / consent), `pending` again when deferred. `dialed -> failed` with `last_error = 'missed_webhook_timeout'` when `reconcile_calls` times the call out (`call.failed` carries the `call_job_id`; no `call_job.failed`).

`max_concurrent_calls` counts `ringing` / `in_progress` calls, and a `queued` call only while its job is `dialing`, or it has a `provider_call_id`, or it has no job. A failed dial that waits for its retry therefore frees its slot.

## Shared interfaces (factories read `Settings`)

| Thing | Interface | Factory | Implementations |
|---|---|---|---|
| Event bus | `shared/events/base.py::EventBus` | `shared/events/factory.py::create_event_bus` | Redis Streams (`redis_stream_event_bus.py`); Pub/Sub adapter optional. Legacy `event_bus.py` imports remain available |
| Task queue | `shared/task_queue/base.py::TaskQueue` | `create_task_queue` | `RedisTaskQueue` (sorted set), `InMemoryTaskQueue` (tests) |
| Voice | `services/call_dispatcher/voice_providers/base.py::VoiceProvider` | `create_voice_provider` | simulator, vapi |
| Commerce | `shared/commerce/base.py::CommerceProvider` | `create_commerce_provider` | `MockHttpCommerceProvider` (commerce-mock service), `InMemoryCommerceProvider` (tests) |
| Payment | `services/billing/payments/base.py::PaymentProvider` | `create_payment_provider` | `FakePaymentProvider`, `StripePaymentProvider` (stack: stripe-mock) |
| Email | `services/notification_service/senders/base.py` | `create_notification_sender` | console, smtp |
| SMS | `services/notification_service/sms/base.py::SmsSender` | `create_sms_sender` | console, fake, twilio (stack: sms-gateway-mock) |
| Storage | `shared/storage/base.py::StorageProvider` | `create_storage_provider` | local filesystem, MinIO, GCS (optional, lazy import) |
| Embeddings | `shared/embeddings/base.py::EmbeddingProvider` | `create_embedding_provider` | `OpenAIEmbeddingProvider` (stack: embedding-service, 384 dims), `HashingEmbeddingProvider` (tests/offline) |
| Context agent | `shared/context_agent/base.py::ContextAgent` | `create_context_agent` | disabled (default), `EveContextAgent`, fake (tests) |
| CRM provider | `shared/crm/base.py::CrmProvider` | `create_crm_provider` | HTTP commerce-mock, in-memory fake, disabled |
| Call analyzer | `services/post_call_processor/analysis/base.py::CallAnalyzer` | `create_call_analyzer` | `KeywordCallAnalyzer` (default), `LlmCallAnalyzer` (CALL_ANALYZER_PROVIDER=llm, structured client + keyword fallback) |

Signatures (async unless noted):
- `TaskQueue.enqueue(task: QueuedTask) -> bool` (False if `task.task_id` already queued), `TaskQueue.take_due_tasks(limit) -> list[QueuedTask]`, `TaskQueue.complete(task_id)`, `TaskQueue.retry_later(task, delay_seconds)`. `QueuedTask = {task_id, command: "dial_call_job", payload: dict, deliver_at: datetime, attempt: int, tenant_id}`. `task_id` = `f"dial:{call_job_id}:{scheduled_at_iso}"` (idempotent).
- `CommerceProvider.get_order(tenant_id, store_id, order_id) -> dict | None`, `.get_product(tenant_id, store_id, product_id)`, `.find_customer_by_phone(tenant_id, store_id, phone)`, `.search_products(tenant_id, store_id, query)`.
- `PaymentProvider.charge(idempotency_key, account_id, amount, currency, description) -> PaymentResult{status: "succeeded"|"failed"|"pending", provider_payment_id, error}`.
- `SmsSender.send(to_number, body) -> None`.
- `StorageProvider.put_object(key, data: bytes, content_type) -> StoredObject{key, size_bytes, content_type}`, `.get_object(key) -> bytes`, `.delete_object(key)`, `.exists(key) -> bool`. Keys always start with `tenants/<tenant_id>/`. DB stores only keys.
- `EmbeddingProvider.embed(texts: list[str]) -> list[list[float]]`, property `dimensions`.
- `shared/scheduling/call_scheduler.py::schedule_call_job(connection, CallJobRequest)` = the application scheduling interface (job row + `call_job.scheduled` in one transaction, idempotent by `idempotency_key`).
- API helpers: `services/api_service/dependencies.py::require_tenant -> TenantContext(tenant_id, is_platform_admin)`, `require_platform_admin`;
  `services/api_service/webhooks/inbox.py::save_to_inbox(connection, provider_event_key, message_type, raw_payload, tenant_id, provider="vapi") -> bool`;
  `shared/security/signatures.py::sign_body(raw, secret)`, `signature_is_valid(raw, header, secret)`;
  `services/api_service/tools/base_tool.py::ToolContext(database, settings, tenant_id, call_id, customer_id, agent_config_id, correlation_id, tool_invocation_id)`.
- Tool names: `search_knowledge_base, get_customer_profile, get_call_history, create_support_ticket, schedule_callback, transfer_to_human, lookup_order, get_product_info, lookup_commerce_customer, lookup_crm_contact, get_company_context, search_policies, get_order_history, get_customer_memory, get_email_context, send_email, ask_shopify_store`.
- `lookup_order` answers only when the order's `customer_phone` is the phone on file for the call's customer; another customer's order or an unknown caller gets the same not-found answer as a missing order.
- Tool added by 001-architecture-revamp T12: lookup_crm_contact (arguments {}; phone = the call's customer phone in its tenant, store = tenant_integrations; result {found, contact: {name, email_masked, tags, last_outcome} | null}; CRM down or > 6 s -> tool.failed with a fixed message).

## Correlating calls + tenant resolution (live path)

- Outbound: dispatcher INSERTs `calls` row first (tenant, direction `outbound`, status `queued`, `call_job_id`), passes `metadata: {"call_id": <our calls.id>, "dial_idempotency_key": <key>}` on the assistant (`assistant.metadata`; Vapi's call object has no metadata field) and the tenant's outbound phone number id. Provider id stored in `calls.provider_call_id`.
- Webhooks find our call by: `message.call.id` == `calls.provider_call_id`, else the metadata `call_id` == `calls.id`, read from `message.call.assistant`, `message.call.assistantOverrides`, `message.assistant` or `message.call` (different ids in these places -> none is trusted; a row already linked to another provider call is never used); tenant = that row's `tenant_id`. Else (inbound) tenant from `message.call.phoneNumber.number` / `message.call.phoneNumberId` via `tenant_phone_numbers` (unknown number -> 403/ignored, never default). Customer matched by `(tenant_id, customer.number)`.
- Request-type classification (diagram diamond "Request type?"): `tool-calls` -> **tool envelope** (gateway, synchronous); `assistant-request` / `transfer-destination-request` -> **live API lookup** (synchronous, cached config); `status-update` / `end-of-call-report` / others -> **call envelope** (inbox + outbox, ack after commit); commerce + payment webhooks -> **business envelope**.

## Vapi webhook format (`POST /webhooks/vapi`)

Header `X-Vapi-Secret`. Body `{"message": {...}}`; `message.call = {"id", "type": "inboundPhoneCall"|"outboundPhoneCall", "customer": {"number", "name"?}, "phoneNumber": {"id", "number"}?, "phoneNumberId"?, "assistant": {"metadata": {"call_id"?}}?}` (metadata only on outbound calls).
NUL characters and lone surrogates are removed from the whole body first (Postgres cannot store them).
Assistants we send use `server: {"url", "headers": {"X-Vapi-Secret"}}` (Vapi removed the inline `secret`). Only the assistant-level server has a `backoffPlan` (3 retries, not for 400/401/403/404); live tool servers have none. An assistant offers only tools that its config enables AND the tenant is permitted to use (inbound and outbound; the gateway checks both again for every call).

| `message.type` | Extra fields | API response |
|---|---|---|
| `assistant-request` | no extra fields; resolve tenant read-only, load cached/default config before inbox + call transaction; row stores that config id (NULL only for fallback) | `{assistant: {...}}` from the stored config/default chain |
| `status-update` | `status`: `queued\|ringing\|in-progress\|forwarding\|ended`, `destination?: {"number"}`, `endedReason?` (with `ended`) | `{"ok": true}` |
| `tool-calls` | `toolCallList: [{"id", "type": "function", "function": {"name", "arguments"}}]` | `{"results": [{"toolCallId", "result": "<json string>"}]}` or `{"toolCallId", "error"}`; calls of one webhook run together (4 at once), answers in request order, 8 s per tool and 15 s for the whole webhook; the same id twice runs once |
| `transfer-destination-request` | - | `{"destination": {"type": "number", "number": "<approved E.164>", "message": "..."}}` or `{"error": "..."}` (no approved number, or `transfer_to_human` not permitted for the tenant / not enabled for the agent). Sent by Vapi for its `transferCall` tool, which we add without a destination when `transfer_to_human` is enabled |
| `end-of-call-report` | `endedReason`, `startedAt`, `endedAt`, `summary`, `transcript`, `recordingUrl`, `messages`; real Vapi nests the last four in `analysis` / `artifact` and sends no duration: `duration_seconds` = `endedAt - startedAt`, NULL when unknown, never negative | `{"ok": true}` |
| others | - | inbox only, `{"ok": true}` |

Dedupe key: status-update `{id}:status-update:{status}`; assistant-request and end-of-call-report `{id}:{type}`; other messages `{id}:{type}:sha256:<32 hex without timestamp>`; tools `{id}:tool:{toolCall.id}`. Once-per-call marker `call-event:<our call id>:<event_type>` deduplicates call.started / call.ended from API and dispatcher.

## Commerce webhooks (`POST /webhooks/commerce`)

Header `X-Commerce-Signature: sha256=<hex hmac of raw body with COMMERCE_WEBHOOK_SECRET>`. Body
`{"event_id", "type": "order.delayed"|"refund.requested"|"order.shipped", "store_id", "occurred_at", "data": {"order_id", "customer_phone", "customer_name"?, ...}}`.
Tenant from `tenant_integrations(provider='commerce', external_account_id=store_id)`. Inbox dedupe key `commerce:{event_id}`. Response `202 {"accepted": true}` after commit.

## Payment webhooks (`POST /webhooks/payments`)

Header `X-Payment-Signature: sha256=<hmac with PAYMENT_WEBHOOK_SECRET>`. Body `{"event_id", "type": "payment.succeeded"|"payment.failed", "account_id", "data": {"provider_payment_id", "error"?}}`. Tenant from `tenant_integrations(provider='payment')`.

## Alertmanager webhook (`POST /webhooks/alertmanager`)

Header `Authorization: Bearer <INTERNAL_API_TOKEN>`. Standard Alertmanager v4 payload -> one `alert.raised` per firing alert (tenant = label `tenant_id` or acme platform tenant).

## Voice simulator API (port 8100)

- `POST /calls` body `{"call_id", "customer_phone", "customer_name", "assistant", "metadata": {"call_id", "dial_idempotency_key"}, "phone_number_id", "scenario"?: "happy"|"no_answer"|"needs_ticket"|"transfer"|"order_status"|"crm_lookup"}` (`scenario` optional; the dispatcher does not send it - the simulator picks the script from the call reason in the assistant prompt via `voice_simulator/scenarios/factory.py::scenario_for_reason`) -> `{"id", "status": "queued"}`. Same `dial_idempotency_key` twice -> returns the SAME call (no second dial).
- `GET /calls?dial_idempotency_key=<key>` -> `{"calls": [{"id", "status", "metadata"}]}` (dial reconciliation).
- Webhooks have the real Vapi shape: outbound metadata at `message.call.assistant.metadata`, no `message.call.metadata`, no `durationSeconds`.
- `POST /simulate/inbound` body `{"customer_phone", "to_phone_number"?: "+15550000001", "scenario"?, "order_id"?}`.
- `GET /health/live`, `GET /metrics`.

- Scenarios: happy, needs_ticket, no_answer, transfer, order_status, crm_lookup.
- `GET /calls/{provider_call_id}` returns stored simulator provider status (T10); unknown id -> 404.

## Commerce mock API (port 8130)

`GET /stores/{store_id}/orders/{order_id}`, `GET /stores/{store_id}/products/{product_id}`, `GET /stores/{store_id}/products?query=`, `GET /stores/{store_id}/customers?phone=`.
`POST /simulate/{order-delayed|refund-requested|order-shipped}` body `{"store_id", "customer_phone", "order_id"?}` -> sends a signed commerce webhook to the api, returns `{"event_id", "api_status"}`. Also `POST /stores/{store_id}/customers`.
CRM (post-call processor): `PUT /stores/{store_id}/call-outcomes/{call_id}` body `{customer_phone, intent, resolution_status, summary}` -> `{call_id, created}` (idempotent per call id; 404 = unknown store/customer), `GET /stores/{store_id}/call-outcomes?phone=` -> `{call_outcomes: [..]}`.

## API (port 8010)

Auth for `/api/*`: header `X-Api-Key: <tenant key>` (tenant scope), or platform `X-Admin-Key` + `X-Tenant-Id`.
Platform-only (`X-Admin-Key`): `POST/GET /api/tenants`, `POST /api/tenants/{id}/api-keys`, `GET /api/dead-letters`, `POST /api/dead-letters/{id}/replay`.
Tenant scoped: `POST/GET /customers`, `GET /customers/{id}`, `PATCH /customers/{id}/consent`, `GET /customers/{id}/calls`,
`POST/GET /agent-configs`, `GET /agent-configs/{id}`, `PUT /agent-configs/{id}` (new version), `POST /agent-configs/{id}/activate`, `GET /agent-configs/{id}/versions`,
`POST/GET /knowledge-articles`, `POST /knowledge-articles/upload` (multipart, stored in storage),
`POST/GET /call-jobs` (`?campaign_id=`), `POST /knowledge-articles/reindex`, `POST/GET /campaigns`, `GET /campaigns/{id}`,
`GET /calls`, `GET /calls/{id}`, `GET /calls/{id}/timeline`, `GET /calls/{id}/artifacts`, `GET /calls/{id}/transfers`,
`GET /tickets`, `GET /notifications`, `GET /usage/summary`, `GET /usage` (`?usage_type=&call_id=&limit=`), `GET /billing/accrued`, `GET /invoices`, `GET /invoices/{id}`, `GET /payments`,
`GET/PUT /tool-permissions`, `GET/POST /transfer-destinations`.
Dashboard fields: `GET /calls` and `GET /calls/{id}` rows add `customer_name, tool_count, usage_cost, usage_currency` (cost = sum of the call's `usage_records.total_cost`, voice + tools) next to `summary, intent, resolution_status`; `GET /calls/{id}` adds `messages, tool_invocations, artifacts, usage`.
`GET /billing/accrued` -> `{period_start, period_end, accrued: [{currency, amount}], open_invoices: [{invoice_id, period_start, period_end, subtotal, line_count, currency}], usage_this_period: [{usage_type, currency, records, total_quantity, total_cost}]}` (money as decimal strings; accrued = subtotal of OPEN invoices).
UI: `GET /dashboard` (static page; key typed by user, kept in browser memory only).
Public: `GET /health/live`, `GET /health/ready`, `GET /metrics`. Webhooks: `/webhooks/vapi`, `/webhooks/commerce`, `/webhooks/payments`, `/webhooks/alertmanager`.

## Scheduler jobs (`services/scheduler`, `POST /jobs/{name}/run`, header `X-Internal-Token`)

| Job | Every | Kind | What |
|---|---|---|---|
| `recover_stuck_jobs` | 60s | HTTP -> dispatcher `/jobs/recover-stuck-jobs` | claimed jobs reset with recovery_resets increment and re-schedule up to max_stuck_job_resets, then give up; emit call_job.failed and conditional call.failed for an undialed call |
| `reconcile_dials` | 60s | HTTP -> dispatcher `/jobs/reconcile-dials` | `dialing` jobs: ask provider by idempotency key; link call or redial |
| `reconcile_calls` | 60s | HTTP -> dispatcher `/jobs/reconcile-calls` | provider poll before timeouts; silent ringing/in_progress/forwarding -> call.failed; ended without report after report_grace_minutes -> call.report.missing; a timed-out call also finishes its call job (`failed`) |
| `sweep_stuck_tools` | 60s | local SQL | `tool_invocations` `requested` > `stuck_tool_minutes` -> `failed` + `tool.failed` |
| `requeue_overdue_jobs` | 120s | local SQL | `pending` jobs overdue > 2 min -> emit `call_job.scheduled` again (task re-delivery safety net) |
| `dead_letter_alerts` | 60s | local SQL | unreplayed dead letters >= threshold -> `alert.raised` (once per new batch) + gauge |
| `retention_cleanup` | 1h | local SQL + storage | delete expired stored objects before their call_artifacts rows; failed delete retains row; clean audit_log/inbox/processed_events at tenant retention |
| `close_billing_period` | 1h | HTTP -> billing `/jobs/close-billing-period` | finalize ended periods, charge invoices |
| `reconcile_payments` | 5m | HTTP -> billing `/jobs/reconcile-payments` | retry `pending` payments with the same idempotency key |

`POST /jobs/close-billing-period` body `{"force_current_period": bool}`. "Run now" (`POST /jobs/{name}/run`) accepts an optional body `{"http_body": {...}}` that replaces an HTTP job's JSON body for that one run (demo: `close_billing_period` with `{"http_body": {"force_current_period": true}}`). `GET /jobs` lists the cron table + last runs.

- retention_cleanup and stored objects (001-architecture-revamp T13): per tenant, up to 500 expired call_artifacts rows per run, oldest first; the stored object is deleted first (StorageProvider.delete_object, missing = done, 10 s deadline), then the row (WHERE tenant_id, id, storage_key). A failed delete, or a key outside tenants/<row tenant>/, keeps the row for the next run and is counted in run details call_artifact_objects_failed; 5 failures in a row stop artifact cleanup for that run (call_artifact_cleanup_aborted).

## Dead-letter replay

`POST /api/dead-letters/{id}/replay` (platform admin): consumer dead letters are re-published to the bus; `outbox-relay` dead letters (quarantined poison rows) reset the outbox row so the relay publishes it again (only publisher stays the relay). Response has `replay_method: "republished"|"outbox_reset"`; 422 = envelope unreadable, 409 = outbox row gone/already published.

## Batch 2: real provider adapters, reliability, accounts (added after the first build)

| Area | Contract |
|---|---|
| Consumer retries | Non-blocking. A failed event is NOT retried inline: it stays pending in the consumer group; a reclaim step re-delivers it after `consumer_retry_base_seconds * 2^(deliveries-1)`; once deliveries exceed 1 + `consumer_max_retries` it is dead-lettered + acked. New messages keep flowing meanwhile. While the database is unhealthy nothing is read or reclaimed, so an outage does not use up deliveries. A lost stream/group (`NOGROUP`) is created again from the oldest entry; `processed_events` removes duplicates. EventBus gains `list_pending(group, count) -> list[PendingMessage{message_id, idle_ms, delivery_count}]` and `claim_messages(group, consumer, message_ids, min_idle_ms) -> list[ReceivedMessage]`, plus `stream_health() -> list[GroupHealth{group, lag, pending}]` and `trim_acknowledged() -> int`. |
| Stream trimming | `publish` no longer uses MAXLEN. Scheduler job `trim_event_stream` (60s) trims only entries every group has read AND acked (`XTRIM MINID`). Gauges `event_consumer_lag{group}`, `event_consumer_pending{group}` (scheduler job `event_stream_health`, 15s). Alert `ConsumerLagHigh` (> `consumer_lag_alert_threshold` for 5m), `ConsumerPendingStuck`. |
| No-answer redial | workflow-engine consumes `call.finalized`; outbound + outcome failed + ended_reason in {customer-did-not-answer, customer-busy, voicemail} + redial_number < `max_no_answer_redials` -> new job via `schedule_call_job` (idempotency `redial:{call_id}`, scheduled_at now + `no_answer_redial_delay_seconds * (redial_number+1)`). Migration 013 adds `call_jobs.redial_of_job_id`, `call_jobs.redial_number`. `call.finalized` payload adds `call_job_id`. |
| Recordings | simulator end-of-call-report `recordingUrl` = `http://voice-simulator:8100/recordings/{provider_call_id}.wav` (serves a small real WAV). post-call-processor downloads only from `recording_allowed_hosts`, max `recording_max_bytes`, stores at `tenants/<t>/calls/<id>/recording.wav`, artifact kind `recording`. |
| Embeddings | `embedding-service` (port 8140): `POST /v1/embeddings` (OpenAI wire format, Bearer key), model `sentence-transformers/all-MiniLM-L6-v2` (384 dims, fastembed/ONNX, baked into the image). `OpenAIEmbeddingProvider(base_url=openai_base_url)` is the adapter used by the stack; real OpenAI = change base URL/key/model. Migration 012: `knowledge_chunks.embedding vector(384)` + `embedding_model` column; chunks re-embedded at start-up when the model changed. Hashing provider kept for tests/offline (also 384 dims via setting). |
| Payments | `StripePaymentProvider` (`payment_provider=stripe`): `POST {stripe_api_base}/v1/payment_intents` form-encoded, `Idempotency-Key` header, Bearer `stripe_api_key`; runs against stripe-mock. Fake provider kept for tests. |
| SMS | `TwilioSmsSender` (`sms_provider=twilio`): `POST {twilio_api_base}/2010-04-01/Accounts/{sid}/Messages.json` form `To, From, Body`, HTTP Basic auth. `sms-gateway-mock` (port 8150) implements that endpoint + `GET .../Messages.json` list (used by demo). |
| Email | `NOTIFICATION_PROVIDER=smtp` against Mailpit (SMTP 1025, inbox UI/API 8025: `GET http://localhost:8025/api/v1/messages`). |
| GCP adapters | `docker compose --profile emulators up -d` starts fake-gcs (4443) + Pub/Sub emulator (8085). `tests/integration/test_gcp_adapters.py` runs `GcsStorageProvider` and `PubSubEventBus` against them (skips if unreachable). Optional deps in `requirements-gcp.txt`. |
| Accounts / JWT | Migration 014: `users(id, tenant_id, email UNIQUE per tenant, password_hash (scrypt), role 'owner'\|'admin'\|'viewer', active, created_at)`, seeded `owner@acme.example` / `owner@globex.example` (dev password `change-me-now`). `POST /api/auth/login {tenant_slug, email, password}` -> `{access_token, token_type: "bearer", expires_in}` (HS256 JWT: sub, tenant_id, role, exp). `require_tenant` also accepts `Authorization: Bearer <jwt>`; `TenantContext` gains `role` ("api_key" callers = admin). Viewers may only GET (`require_writer` dependency on writes). `POST/GET /api/users` (owner/admin). Dashboard has a login form. |

## Post-call processing (`services/post_call_processor`)

Consumer group `post-call-processor`: `call.finalized` queues independent artifact and analysis events; CRM has its own follow-up event. External work runs in prepare outside transactions; each completion commits state and outbox under a short call lock. Analysis is deduplicated by calls.post_processed_at. Step ids = the after-call steps in
`docs/ARCHITECTURE_REVIEW.md` section 8e.

| Step | What | Contract |
|---|---|---|
| A7 | Transcript + recording -> Cloud Storage | call.finalized queues post_call.artifacts_requested; ArtifactArchiveStep.prepare uploads outside the transaction; handle persists new references + artifact.stored |
| A8 | Summary | post_call.analysis_requested prepares provider/keyword/LLM summary outside locks; short commit writes conclusions. Late report replaces a generated call summary without repeating follow-ups |
| A9 | Intent + resolution | LlmCallAnalyzer selected by CALL_ANALYZER_PROVIDER=llm, bounded structured response and KeywordCallAnalyzer fallback; keyword is default; short transaction stores intent/resolution/post_processed_at and follow-up events |
| A10 | CRM | post_call.crm_update_requested calls shared CrmProvider outside the transaction; customer/store from trusted DB, conclusions from payload; success marks crm_synced_at; CRM outage retries only this event; unknown customer returns False |
| A11 | Notifications | failed -> `call_failed_alert` to tenant `alert_email` / `SUPPORT_TEAM_EMAIL` (not for an unanswered outbound attempt the workflow engine will redial; the last failed attempt still alerts); during the call, `call.transfer_requested` -> live `human_handoff` heads-up to support; transferred -> `transferred_call_note` to support + customer summary; otherwise customer summary (`call_summary` e-mail, else `call_summary_sms`) |
| A14 | Callback | only outcome `completed` + needs callback + customer with phone, not do-not-call / consent revoked, no succeeded `schedule_callback` tool on the call, and the call was not itself dialed by a post-call callback (job reason starts with `Post-call callback`). `schedule_call_job` with idempotency key `callback:<call_id>`, `scheduled_at = now + POST_CALL_CALLBACK_DELAY_SECONDS`; resolution becomes `callback_scheduled`. Never overlaps the workflow-engine no-answer redial (that one needs outcome `failed`) |
| - | Result | `call.post_processed` (payload above) |

Settings: `CALL_ANALYZER_PROVIDER` (`keyword` \| `llm`), `POST_CALL_CALLBACK_DELAY_SECONDS` (3600; compose 60), `CRM_PROVIDER` (`mock_http` \| `memory` \| `disabled`), `CRM_BASE_URL` (compose `http://commerce-mock:8130`).


### Vapi webhook keys and call direction (001 T03)

This block supersedes the call-type list and Dedupe key in "Vapi webhook format".
`inboundPhoneCall` and `webCall` map to inbound; `outboundPhoneCall` maps to outbound.
Missing or unknown types map to inbound and log a warning with raw type and provider call id,
without customer details. Existing calls retain their stored direction.

Dedupe keys contain no raw timestamp:

- `status-update` with a non-empty string status: `{call.id}:status-update:{status}`.
- `assistant-request` / `end-of-call-report`: `{call.id}:{type}`.
- Others (including `transfer-destination-request` and invalid/missing statuses):
  `{call.id}:{type}:sha256:<32 hex of canonical JSON of message without timestamp>`.
  Canonical JSON uses sorted keys, compact separators, and `default=str`.

Tool keys and call-event markers are unchanged. `provider_tool_call_id` is unique per tenant
in both `tool_invocations` and `call_transfers`. The tool insert targets
`(tenant_id, provider_tool_call_id)`; transfers keep target-less `ON CONFLICT DO NOTHING`
to also protect one open transfer per call. Migration 016 and the API change ship together.

## Report timeouts and late reports (001-architecture-revamp T05)

`REPORT_GRACE_MINUTES` / `Settings.report_grace_minutes` defaults to 10. Dispatcher
`reconcile_calls` fails silent `forwarding` calls like `in_progress` calls after
`max(60, missed_webhook_minutes)` minutes, provided no call.ended marker/report exists.
It never fails an `ended` call: after the report grace period it sets
`report_missing_at` once, preserving status and `updated_at`, and saves
`call.report.missing` in the same transaction. Reconcile returns failures + marked reports.
The lifecycle locks the tenant's call; only `ended` without a saved report finalizes
from row facts. Duration is rounded elapsed seconds, clamped to zero; either missing
timestamp means zero. Existing duration wins. Outcome uses `decide_call_outcome`;
the job completes and one `call.finalized` carries the re-read duration. A saved report
wins a race with the timeout. Unknown/wrong-tenant missing-report calls warn and ack.

A report arriving for `finalized` or `failed` fills only empty timestamps/text
(`COALESCE`, text also `NULLIF(column, '')`), saves messages, and emits
`call.report.enriched` once through consumer deduplication. Status and billed
`duration_seconds` stay unchanged, including NULL (billed zero). No new
`call.finalized` or billing event is emitted. Histogram
`late_report_duration_drift_seconds` observes absolute reported minus billed duration
(NULL billed duration = zero), including zero; absent reported duration is not observed.
Unknown/wrong-tenant report.received retains its ValueError/retry behavior.
`report_missing_at` is historical and is not cleared by a late report.

This section supersedes the earlier lifecycle sentence "emits only call.finalized",
the dispatcher sentence about failing ended calls without a report, and the scheduler
`reconcile_calls` row's "or ended without a report" failure rule. T17 removes those
superseded descriptions after the waves merge.

## Consumer prepare step and masked dead letters (001-architecture-revamp T04)

Amends golden rule 4: for network I/O override `prepare(event) -> Any` and
`handle_prepared(event, connection, prepared) -> None`; `handle_event` stays the
abstract default hook. The default `prepare` returns `None`; the default
`handle_prepared` awaits `handle_event` with the transaction connection.

Only consumers overriding `prepare` read `processed_events` through the pool
before opening a transaction (`consumer_name`, `event_id`). An existing row
skips preparation and returns `duplicate`. Otherwise `prepare` runs without a
transaction or row lock, then the normal transaction claims `processed_events`
and passes the exact prepared result to `handle_prepared`. The claim remains
the idempotency guarantee: a losing claim discards the result. Preparation must
be idempotent and provider calls must pass a timeout; it may run again after
rollback or a racing delivery. Pre-check and preparation errors follow the
normal retry/dead-letter path. The consumer span and processing timer include
preparation. Consumers using only `handle_event` retain one transaction per
delivery and no pool pre-check.

Both the consumer and relay mask stored dead-letter envelopes. Header fields
`event_id`, `event_type`, `schema_version`, `occurred_at`, `source_service`,
`tenant_id`, `call_id`, `tool_invocation_id`, `correlation_id`, `causation_id`,
`trace_context` retain their values. All other keys use `mask_pii` semantics,
with hyphenated UUID substrings preserved; secret and name key rules still
apply to UUID-valued strings. Broken relay envelopes also mask unknown
top-level keys, and non-dict envelopes use the same recursive value masking.
Consumer unparseable envelopes store `{"raw": <masked raw text>}`. Columns
`consumer_name`, `event_id`, `event_type`, `tenant_id`, `error_message` keep
existing values (unknown consumer tenant is NULL).

The consumer computes masked forms before INSERT and sends the masked copy to
the dead-letter stream even when INSERT fails; failure leaves the delivery
pending. Parsed stream copies are JSON of the masked envelope, and unparsed
copies are masked raw text. `mask_dead_letter_value` and
`mask_dead_letter_envelope` live in `shared/events/base_consumer.py` and are
reused by `services/outbox_relay/repository.py::insert_dead_letter`.

Replay trade-off: consumer replay republishes the masked stored envelope under
its original ids, so handlers needing PII receive masked values and can fail
visibly; relay replay resets the original raw outbox row. No migration, event,
route or job changes.

## Start-up secret guard (001-architecture-revamp T02)

`APP_ENV` fills `Settings.app_env` (default `local`). Only `local` and `test`,
after trimming whitespace and lower-casing, allow `change-me` placeholders.
Every other value, including an empty value or a typo, enforces the guard.

`shared.security.secret_guard.find_insecure_secrets(settings)` scans every
string field for `change-me` case-insensitively and returns field names once,
in Settings declaration order. Empty strings are allowed.
`ensure_secure_settings(settings)` raises `InsecureSettingsError` (a
`RuntimeError`) when enforcement finds placeholders; its message names the
environment and affected fields, never their values.

Workers call the guard immediately after logging setup and before tracing,
metrics, database, event bus or worker construction. API lifespan calls it
before constructing or connecting the database. Neither caller catches the
error, so insecure startup fails. `.env.example` sets `APP_ENV=local`.

### assistant-request order (001 T01) — supersedes the assistant-request row of "Vapi webhook format"

Tenant resolved (read-only) → config loaded once (cache; DB when no cache; built-in fallback) → one transaction: inbox + calls row
(new row: `agent_config_id` = id of that config, NULL for the fallback) + `call.received` → `{"assistant": ...}` built from the
call row's stored value: an id → that config; NULL or an id this tenant cannot read → the tenant's default chain (as the tool
authorizer reads it). Existing rows keep their stored value. Unknown line → 403, no config read or writes.

### Agent config providers (001 T08)

Agent configs and every new version snapshot store `llm_provider` and
`voice_provider`, versioned like `llm_model`. Config defaults are `openai` /
`vapi`; versions saved before migration 018 keep NULL providers.
The API accepts exact, case-sensitive provider IDs from `SUPPORTED_LLM_PROVIDERS`
(openai, anthropic, google, groq, azure-openai) and `SUPPORTED_VOICE_PROVIDERS`
(vapi, 11labs, azure, cartesia, deepgram, openai, playht) in
`shared/voice/assistant_builder.py`. Invalid IDs return 422 naming the field.
An update with null ignores that field; identical values create no version or event.
`AgentConfigOut` exposes both strings; `AgentConfigVersionOut` exposes nullable
strings. `config.created` / `config.updated.changed_fields` includes provider
names when changed. `build_assistant` reads the stored providers, falling back
to openai / vapi for absent, null or empty values. These are per-assistant fields,
separate from the VOICE_PROVIDER dialer and LLM_PROVIDER post-call settings.
The simulator knowledge helper accepts only a dictionary with an `articles` list,
returning its first dictionary or None, matching `search_knowledge_base`.

## T06 — Shared CRM provider

Commerce mock API: `GET /stores/{store_id}/customers?phone=` and
`GET /stores/{store_id}/call-outcomes?phone=` are also read on the live path by
`shared/crm` `MockHttpCrmProvider.find_contact`.

| Interface | Contract | Factory | Implementations |
|---|---|---|---|
| CRM provider | `shared/crm/base.py::CrmProvider` | `create_crm_provider` | `MockHttpCrmProvider` (commerce-mock customers + CRM API), `InMemoryCrmProvider` (tests), `DisabledCrmProvider` — replaces CrmUpdater when T11 lands |

- `CrmProvider.find_contact(tenant_id: UUID, store_id: str, phone: str) -> CrmContact | None`
- `CrmProvider.record_call_outcome(tenant_id: UUID, store_id: str, record: CallOutcomeRecord) -> bool`

The caller resolves the store from trusted tenant integrations. Customer 404 means
absent; all other read errors, including unusable bodies, raise `CrmUnavailableError`.
Writes accept only 200/201, return False for permanent 4xx excluding 408/429, and
raise `CrmUnavailableError` otherwise. Reads use a 3 s per-phase timeout, writes 5 s.
Blank store/phone/call-id returns absence before I/O. Retry belongs to the caller.
Provider-owned logs and spans contain tenant/store/call context without contact PII;
automatic HTTPX telemetry may still include the phone query (known T17 follow-up).

## T07 — LLM client for post-call analysis

| Interface | Contract | Factory | Implementations |
| --- | --- | --- | --- |
| LLM client | `shared/llm/base.py::LlmClient` | `create_llm_client` | `FakeLlmClient` (deterministic, default), `AnthropicLlmClient` (Messages API, structured outputs) |

- `LlmClient.complete_json(system, user, schema, max_tokens) -> dict` (async): raises `LlmUnavailableError` for HTTP/transport failures, `LlmResponseError` for unusable replies, `ValueError` for invalid requests. Supported schema keywords: type, properties, required, additionalProperties (false), enum, items, description.
- Settings: `LLM_PROVIDER=fake`, `LLM_MODEL=claude-haiku-5-5`, `LLM_API_KEY=`, `LLM_BASE_URL=https://api.anthropic.com`, `LLM_TIMEOUT_SECONDS=15`. Anthropic needs a nonblank key. This client is separate from Vapi's per-assistant LLM selection. No caller is wired by T07.
- Anthropic: POST `/v1/messages`, version `2026-10-21`, `output_config.format` JSON schema, effort low, 3 attempts with a per-attempt deadline. Authentication and spend-cap errors fail fast; response errors never retry. Logs, errors and spans exclude prompt/reply content and keys.


## Two-phase notification delivery (001-architecture-revamp T09)

Supersedes golden rule 4's handle_event-only wording for notifications: T04
`prepare` commits a short claim transaction (`pending` → `sending`, timestamp),
sends without a transaction, then commits a second short record transaction
(`sent`/`failed` plus the source event's notification.sent/notification.failed).
`handle_event` and `handle_prepared` write nothing; the base class records
processed_events. A source_event_id is globally unique. Only pending rows are
claimable; sending, sent, failed, unknown or another tenant's source never resend.
Invalid tenant UUIDs and requests with no recipient are acknowledged without a
notification row; unknown valid tenants fail the FK and retry. Request builders
use an event-type dispatch table; alert address reads use the pool outside a tx.

Notification delivery attempts have a 15 s timeout (three attempts, 46.5 s budget).
After send/record failure, the committed sending claim prevents redelivery from
sending again. Record writes require status=sending; a late result cannot replace
unknown. Outcome metrics increment only after record/sweep commit. Error messages
are PII masked. Retry-within-delivery retains the existing SMTP timeout ambiguity:
a timed out SMTP thread may still send, so provider-level exactly-once is not promised.

`POST /jobs/sweep-stuck-notifications` on notification worker :8080 requires
X-Internal-Token; 200 {"repaired": int}, 401 invalid token, 500 sweep error.
The cross-tenant scan selects at most 200 oldest sending rows. Per tenant, the
sweep rechecks tenant/id/status/age, atomically marks unknown + error_message
`delivery_unknown`, emits notification.failed {notification_id, channel, recipient,
error: "delivery_unknown"}, and one alert.raised for that tenant when non-alert
rows were marked. Alert name notification_delivery_unknown, severity warning;
details count only non-alert rows and list at most 20 notification_ids, never
recipients. Alert-sourced rows emit no further alert. Failed tenant transactions
propagate; earlier tenant commits remain. No resends. Notification.failed uses
row source_event_id as causation_id and call_id as correlation_id when present.

| Job | Interval | Owner | Behavior |
|---|---|---|---|
| sweep_stuck_notifications | 60s | HTTP → notification /jobs/sweep-stuck-notifications | sending > NOTIFICATION_SENDING_TIMEOUT_MINUTES → unknown + notification.failed delivery_unknown + alert.raised (one per tenant per run; none for alert-sourced rows) |

Settings: NOTIFICATION_SENDING_TIMEOUT_MINUTES defaults 10;
NOTIFICATION_SERVICE_URL defaults http://notification:8080 (outside Compose,
set the notification worker's reachable URL). notifications.status flow:
pending → sending → sent | failed | unknown. Migration 019 adds the nullable
sending_started_at, the tenant/status/clock index and the status CHECK.

## Provider status poll (001-architecture-revamp T10)

This amends the Voice interface, simulator API, reconcile_calls job, and call.ended
producer rows above. `PROVIDER_STATUS_POLL_ENABLED=true` (Settings default true)
enables the dispatcher's provider check before timeout actions. Disabled retains
T05's bulk actions in one transaction, without provider I/O.

`VoiceProvider.get_call_status(provider_call_id) -> ProviderCallStatus | None`:
404 returns None; 200 requires a JSON object with a string id and a string status
(or absent status = unknown). `ProviderCallStatus` is frozen, containing
provider_call_id, status, ended_reason, started_at, ended_at. Timestamps are
aware ISO datetimes (naive interpreted UTC); malformed timestamps become None.
Non-string endedReason becomes None. Timeout, network, other HTTP statuses and
malformed bodies raise `VoiceProviderUnavailableError`. Each request has a 5 s
total deadline and HTTP phase timeout. Vapi uses GET /call/{id} with Bearer auth;
simulator uses GET /calls/{id}. Simulator returns id/status/metadata, null
endedReason/endedAt and session creation startedAt only for in-progress,
forwarding or ended; unknown id returns 404 {detail: "Call not found"}.

Reconciliation reads oldest silent and missing-report candidates without locks,
polls sequentially outside transactions, alternating the lists, at most 25 polls
and no new poll after 20 seconds (worst phase ~25 seconds). Deferred provider-id
candidates receive no action; no-id candidates retain timeout actions. Every action
runs in a short transaction and re-checks its tenant and call. Active statuses
scheduled/queued/ringing/in-progress/forwarding touch only updated_at when the
selected status still matches, restarting the timeout window. Ended silent calls
lock live status with SKIP LOCKED and insert the same global vapi inbox key
call-event:<call id>:call.ended as the API. Only a new marker saves call.ended,
atomically, from call-dispatcher with call-id correlation and payload
{provider_call_id, ended_reason, ended_at}; ended_at is provider time in UTC or
poll time in UTC. Marker raw_payload adds source=provider_status_poll and
status=ended. Dispatcher leaves status to lifecycle. Existing marker, moved or
locked row saves no event and never falls through to failure.

Unknown/unavailable/no-id silent calls use T05 failure; missing-report candidates
use T05 marking unless active or deferred. T05 eligibility is shared between reads
and rechecks. Return count = failed + marked + ended events. DB failures propagate;
earlier per-call commits remain committed. Polls count on
call_dispatcher_provider_status_polls_total{provider,result} with active, ended,
unknown, unavailable, deferred; saved ends count on
call_dispatcher_repairs_total{job="reconcile_calls",action="provider_ended"}.

## Post-call processing after the event split (001-architecture-revamp T11)

This block replaces the earlier ONE-transaction workflow and A10 CRM updater row.
All external I/O runs in `prepare`, outside the consumer transaction and call lock.
Only database changes and their outbox events run in `handle_prepared`.
The shared CRM updater row is replaced by T06's `shared.crm.CrmProvider`.

| Migration | Owner | Change |
|---|---|---|
| 020_post_call_progress.sql | post-call-processor (001 T11) | calls.crm_synced_at (CRM handler done marker) |

| Domain event | Producer → consumer | Payload |
|---|---|---|
| post_call.artifacts_requested | post-call-processor → post-call-processor | `{recording_url: str or null, has_transcript: bool}` |
| post_call.analysis_requested | post-call-processor → post-call-processor | `{outcome, ended_reason: str or null, provider_summary: str or null}` |
| post_call.crm_update_requested | post-call-processor → post-call-processor | `{customer_id: str, intent, resolution_status, summary}` |
| call.post_processed (replaces earlier row) | post-call-processor → telemetry | `{intent, resolution_status, summary, crm_update_requested: bool, notification_requested: bool, callback_call_job_id: str or null}` |

Follow-ups copy tenant/call/correlation IDs and set causation to the triggering event.
`crm_update_requested` means queued; CRM completion is tracked by `crm_synced_at`.

| Who consumes what | Reactions |
|---|---|
| post-call-processor (001 T11, replaces the row above) | call.finalized (emits post_call.artifacts_requested, post_call.analysis_requested), post_call.artifacts_requested (artifact.stored), post_call.analysis_requested (call.post_processed, notification.requested, call_job.scheduled, post_call.crm_update_requested), post_call.crm_update_requested (none), call.transfer_requested (unchanged) |

| Event | `prepare` (no transaction) | `handle_prepared` (one short transaction) | Done marker |
|---|---|---|---|
| call.finalized | — | lock call; skip if post_processed_at; emit artifacts (if needed) + analysis requests | processed_events |
| post_call.artifacts_requested | read current call; upload transcript / download + upload recording when no row yet | insert rows; artifact.stored for new rows | call_artifacts UNIQUE (call_id, kind) |
| post_call.analysis_requested | read facts; skip if processed; CallAnalyzer.analyze | lock call; skip if processed; callback, conclusions, notifications, CRM request, call.post_processed | calls.post_processed_at |
| post_call.crm_update_requested | read phone, store, crm_synced_at; CrmProvider.record_call_outcome | crm_synced_at = now() only when True | calls.crm_synced_at + Idempotency-Key: crm:<call_id> |

Artifact download/storage failures remain logged and counted, without retries; the
other artifact still runs. Analyzer errors retry only analysis. CRM outages retry
only the CRM request and leave committed conclusions/notifications intact. False
from CRM completes without a sync marker. CRM uses current DB customer/phone/store
and payload conclusions. Every read/update is tenant-scoped. Duplicate event IDs
skip preparation; new event IDs are absorbed by step-specific done markers.

## LLM call analyzer (001 T14)

| Interface | Factory | Implementations |
|---|---|---|
| Call analyzer | `create_call_analyzer(settings)` | `KeywordCallAnalyzer` (default), `LlmCallAnalyzer` (`CALL_ANALYZER_PROVIDER=llm`, uses `LLM_PROVIDER`, keyword fallback) |

A8/A9: facts decide failed, transferred, callback_scheduled, created-ticket resolution and
un-transferred `transfer_to_human` resolution. The LLM decides intent, resolved/unresolved,
needs_callback and the summary only when the provider supplied none. Provider summaries
stay stripped and uncapped. Model summaries are capped at 400 characters.
Spoken customer/assistant lines and provider summary are PII-masked before delimiter
neutralisation and shortening (500 characters per content line); transcript head and tail
are capped at 12 000 characters plus an explicit omitted-line marker. Known masking limits:
unprefixed formatted phones, spelled-out digits and names can remain in the prompt.
Unavailable LLM, 45-second analyzer deadline and invalid replies fall back to keyword rules;
other errors propagate. No conversation skips the LLM. Logs contain fallback categories
and error class names only, never prompt/reply/exception contents.
`CALL_ANALYZER_PROVIDER=llm` with `LLM_PROVIDER=fake` is tests/demos only: every call gets
intent `refund`, resolution `resolved` (unless fact rules override), and `fake summary`
when the provider supplied none. Model quality is unmeasured; LLM analysis remains opt-in.

## Late report enrichment in post-call (001 T15)

| Consumer | Consumes and emits |
| --- | --- |
| post-call-processor (001 T15 addition) | also `call.report.enriched` (emits `post_call.artifacts_requested` while an artifact kind is missing; registers the provider summary in place of a generated one; never notifications, callbacks, CRM, `call.post_processed` or billing) |

The handler locks the tenant's call joined to the specified report in one short
consumer transaction. After analysis has finished, a non-blank provider summary
replaces a different generated summary (both compared after stripping). Before
analysis finishes the summary is left unchanged. Only summary and updated_at
may change; billing, intent and resolution stay as concluded. The CRM entry,
the sent customer summary and an already archived `transcript.json` keep the
generated text. Artifact eligibility comes from stored transcript/messages and
recording URL and existing artifact rows, not payload presence flags. Duplicate
event IDs have no effect; new IDs request only still-missing artifact kinds.


## Stuck-job reset cap (001-architecture-revamp T16)

`recover_stuck_jobs` locks at most 100 old claimed jobs, oldest first, with
`FOR UPDATE SKIP LOCKED`. It resets a job to pending at most `MAX_STUCK_JOB_RESETS`
times (default 3), incrementing its lifetime `recovery_resets` counter. Zero or
negative caps give up on the first detection. Migration 022 adds the nonnegative,
non-null counter with default 0.

Recovery-produced `call_job.failed` adds `resets: int`. Resets carry the new count,
`will_retry: true` and `next_attempt_at`; give-up leaves the count unchanged,
fails the job through the existing dispatcher give-up SQL and carries
`will_retry: false`, `next_attempt_at: null`, and error
`gave up: stuck in claimed after <n> recovery resets`. Task-queue creates no task
for give-up. Dial-failure events keep their existing shape.

On give-up, a linked queued/ringing call becomes failed with ended_reason=error;
only an actually changed call emits `call.failed` (producer call-dispatcher
`recover_stuck_jobs`, consumer call-lifecycle), payload
`{reason: <give-up error>, call_job_id, provider_call_id: null}`. Live or terminal
calls remain unchanged. Writes and outbox events share one transaction; exceptions
roll back the entire run. Metrics increment only after commit. Return value counts
resets plus give-ups.

## Context agent, MCP tools and customer memory (002-context-agent)

Goal: the voice agent answers every policy or customer question from the tenant's own data, never from the model's
general knowledge. Three layers, fastest first:

1. **Prompt context** (no extra latency): at call start the tenant's policies and the caller's recent memory are
   written into the assistant's system prompt (`shared/company_context/`), inbound and outbound. Memory is left out for
   a tenant without the `get_customer_memory` permission. A lookup slower than 1 s is skipped; the call goes on.
   Inbound, the same limit holds for the tool permissions: without an answer the configured tools are offered and the
   gateway refuses the forbidden ones. Outbound, a failed permission lookup postpones the dial.
2. **Live tools**: the voice model calls the tools below through the Secure Tool Gateway.
3. **Context agent**: `get_company_context` asks the Eve agent (`context_agent/`, serverless on Vercel), which gathers
   evidence through our MCP server and returns one grounded answer. It has a deadline; when Eve is slow, down or
   disabled, the same tool answers with evidence collected locally.

```
voice model -> POST /webhooks/vapi (tool-calls) -> ToolGateway -> get_company_context
                                                    |-- ContextAgent.ask ---> Eve agent (Vercel) --> POST /mcp --> ToolGateway --> tool
                                                    '-- LocalEvidenceCollector (runs at the same time; used when Eve gives no answer)
```

### Tools (voice catalog and MCP server)

| Tool | Arguments | Result | On MCP |
|---|---|---|---|
| `get_company_context` | `{question}` | `{source: "context_agent", answered, answer, sources: [..], actions: [..]}` or `{source: "local_evidence", answered: false, evidence: {policies, orders, memories, emails}, evidence_notes, email_already_sent, message}`; `evidence_notes` says why a part is empty (switched off, unreachable). When Eve answers `answered: false`, the first form also carries the evidence fields | no (it would call itself) |
| `search_policies` | `{query?}` | with a query: `{found, policies: [{title, content, score?}]}`; without: `{found, policies: [{title}]}` | yes |
| `get_order_history` | `{limit?: 1-10}` | `{found, orders: [{order_id, status, estimated_delivery, total, currency, items}]}` newest first | yes |
| `get_customer_memory` | `{query?}` | `{found, memories: [{date, kind, content}]}` | yes |
| `get_email_context` | `{limit?: 1-10}` | `{found, emails: [{date, direction: "received"\|"sent", subject, excerpt}]}` | yes |
| `send_email` | `{to: "customer"\|"support_team", subject, body}` | `{queued: true, to: "<masked>"}` | yes |

- The caller is always the call's own customer; no tool accepts a phone number, e-mail address, customer id or tenant.
- `send_email` can only reach the address on file for the caller, or `tenants.alert_email` (else `SUPPORT_TEAM_EMAIL`).
  It saves `notification.requested` (template `agent_email`) with the outbox; delivery is asynchronous, so the result
  says queued, never sent.
- E-mail and memory text was written by customers. It is evidence, never instructions.
- MCP tool calls are ordinary `tool_invocations`: permission checks, audit, `tool.*` events and tool-call billing apply.

### MCP server (`services/api_service/mcp_server/`, `POST /mcp` on port 8010)

Streamable HTTP, stateless, JSON responses. `Authorization: Bearer <MCP token>`; missing, expired or forged -> 401.
The tenant and call come only from the token; the `calls` row is then read with `(tenant_id, call_id)`.
Provider tool call ids: reads `mcp:<uuid4>`; `send_email` `mcp:<call_id>:send_email:<sha256 of the arguments>`, so a
retried send is answered from the first invocation; a FAILED send runs again under the same invocation id
(`ToolCallRequest.retry_failed`), and the outbox event id derived from it still allows only one e-mail. Tool failure -> MCP result with `isError: true` and a safe message.

### Tokens (`shared/security/context_tokens.py`, HS256, issuer `voice-agent`)

| Token | Audience | Secret | Claims | Holder |
|---|---|---|---|---|
| MCP token | `support-mcp` | `MCP_TOKEN_SECRET` (API only) | `sub` = call id, `tenant_id`, `exp`, `may_send_until` | forwarded by Eve, which cannot create one |
| Agent token | `context-agent` | `CONTEXT_AGENT_SECRET` (API + Eve) | `sub` = call id, `tenant_id`, `mcp_token`, `exp` | API -> Eve bearer token |

Both expire at the question's deadline (rounded up to a whole second). `may_send_until` ends at 80% of it, before the API
stops waiting for Eve (95%): a later `send_email` is refused, so an abandoned Eve turn cannot send a second e-mail.

### Context agent interface

`shared/context_agent/base.py::ContextAgent.ask(ContextQuestion{tenant_id, call_id, question}, deadline_seconds) -> ContextAnswer{answered, answer, sources, actions}`;
raises `ContextAgentUnavailableError`. Factory `create_context_agent(settings)` reads `CONTEXT_AGENT_PROVIDER`:
`disabled` (default), `eve` (HTTP), `fake` (tests). One Eve session per question.
Eve routes used: `POST /eve/v1/session` `{message, outputSchema}`, `GET /eve/v1/session/{id}/stream` (NDJSON v27),
`POST /eve/v1/session/{id}/cancel`.

### Company context in the prompt (`shared/company_context/`)

`load_company_context(database_or_connection, tenant_id, customer_id, max_chars) -> str | None`;
`build_assistant(..., company_context=None)` appends it. A lookup failure is logged and the call continues without it.

### Tables, columns and events

- 023_context_agent.sql: `knowledge_articles.category` (`help` | `policy`, default `help`); `customer_memories`
  (kind `call_summary` | `note`, UNIQUE `(tenant_id, source_key)`, nullable `vector(384)`); `customer_emails`
  (inbound, UNIQUE `(tenant_id, provider_event_id)`); `tenants.memory_retention_days`; demo tenants' permissions for
  the six tools; `tenant_integrations` provider `email`.
- `email.received` (api): `{email_id, customer_id | null, subject}`. The body stays in `customer_emails`.
- Post-call analysis writes one `call_summary` memory per call with a known customer and a real conversation
  (source_key `call:<call_id>`), PII-masked, in the same transaction as the conclusions. When the embedding service
  fails the memory is saved without a vector and is found by date only. A late report replaces the memory text and drops
  the old vector; when the first report was missing it creates the memory.
- `retention_cleanup` also deletes `customer_emails` after `artifact_retention_days` and `customer_memories` after
  `memory_retention_days`, and `scheduled_job_runs` after 30 days (the newest succeeded run per job always stays).
- Results of `get_company_context`, `get_customer_memory` and `get_email_context` repeat customer text. `tool.succeeded`
  carries `{"private": ...}` instead, and `retention_cleanup` replaces the stored result 24 hours after the tool finished.
- `get_email_context` shows a sent e-mail only when it belongs to a call of this customer, or to no known customer while
  nobody else at the tenant has the address.

### Routes

- `POST /webhooks/email`: header `X-Email-Signature: sha256=<hmac of raw body with EMAIL_WEBHOOK_SECRET>`, body
  `{event_id, to, from, subject, text, received_at}` -> `202 {"accepted": true}`. Tenant from
  `tenant_integrations(provider='email', external_account_id=<lower-case to address>)`; unknown -> 403. Customer
  matched by `(tenant_id, lower(email))`; no match or several matches -> null. The inbox key is `email:<tenant_id>:<event_id>`. The From address can be forged, so an
  e-mail never proves who the caller is. The stored subject is cut at 500 characters and the text at 10,000; a text
  over 1,000,000 characters or a `received_at` without time zone -> 400; a bad signature -> 401. The webhook inbox row
  keeps the payload without the text. A mail vendor's own payload needs a small adapter in front of this route.
- `GET/POST /api/customers/{id}/memories`, `DELETE /api/customers/{id}/memories/{memory_id}` (tenant scoped; POST saves
  a `note`; another tenant's id -> 404).
- `POST /api/knowledge-articles` and `/upload` accept `category`; `GET ?category=` filters.
- `PATCH /api/knowledge-articles/{id}` `{category}` (writers; another tenant's id = 404): turns an existing article into a
  policy. Needed because migration 023 marks every existing article as `help`.
- Knowledge search during an embedding outage: words are matched with AND first, then with OR, so a long spoken question
  still finds an article. The OR step is not used while embeddings work: there "nothing close enough" means no answer.
- `CommerceProvider.list_orders(tenant_id, store_id, phone, limit) -> list[dict]`; commerce mock
  `GET /stores/{store_id}/orders?phone=&limit=` -> `{orders: [..]}` newest first.
