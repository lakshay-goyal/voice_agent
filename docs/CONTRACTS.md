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
| call-lifecycle | services/call_lifecycle | 9103 metrics | Call Lifecycle Manager | Consumer: call state, history, transfers, artifacts, finalization |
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
4. Consumers subclass `shared.events.BaseEventConsumer` and only write `handle_event(event, connection)`. Use `connection` for all writes.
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

## Domain events (`shared/events/event_types.py`)

Envelope = `shared/events/domain_event.py::DomainEvent`, `schema_version` 2:
`event_id, tenant_id, call_id, tool_invocation_id, correlation_id, causation_id, event_type, occurred_at, schema_version, source_service, trace_context, payload`.
Version-1 envelopes (no tenant) are upgraded on read by `upgrade_envelope()` (tenant = acme). `call_id` is OUR `calls.id`.

| Event | Producer | Payload |
|---|---|---|
| `call.received` | api | `{provider_call_id, customer_phone, customer_id \| null, tenant_phone_number}` (inbound only) |
| `call.started` | api | `{provider_call_id, direction, customer_id, customer_phone, started_at}` |
| `call.ended` | api | `{provider_call_id, ended_reason, started_at, ended_at, duration_seconds, summary, transcript, recording_url, messages: [{role, content, spoken_at}]}` |
| `call.failed` | dispatcher | `{reason, call_job_id, provider_call_id \| null}` |
| `call.transfer_requested` | api (tool / transfer-destination-request) | `{transfer_id, reason, customer_id, destination_id, destination_number}` |
| `call.transferred` | api (status-update `forwarding` / end-of-call-report) | `{transfer_id, destination_number, status: "forwarded"\|"failed", ended_reason}` |
| `call_job.scheduled` | scheduling interface | `{call_job_id, customer_id, scheduled_at, reason, campaign_id \| null}` (call_id null) |
| `call_job.dialed` | dispatcher | `{call_job_id, provider_call_id, attempt}` |
| `call_job.failed` | dispatcher | `{call_job_id, error, attempt, will_retry, next_attempt_at \| null}` (a provider error whose outcome is unknown leaves the job in `dialing` for `reconcile-dials` instead) |
| `call_job.deferred` | dispatcher | `{call_job_id, reason: "outside_calling_hours"\|"daily_quota_reached"\|"concurrency_limit", next_attempt_at}` |
| `call_job.blocked` | dispatcher | `{call_job_id, customer_id, reason: "do_not_call"\|"no_consent"\|"tenant_suspended"}` |
| `call_job.reconciled` | dispatcher | `{call_job_id, outcome: "call_found"\|"redial_scheduled", provider_call_id \| null}` |
| `tool.requested` | api | `{tool_name, arguments, provider_tool_call_id}` (envelope.tool_invocation_id set) |
| `tool.succeeded` | api | `{tool_name, result, duration_ms}` |
| `tool.failed` | api / scheduler (stuck sweep) | `{tool_name, error, duration_ms}` (`error="not_authorized"` when denied) |
| `call.finalized` | call-lifecycle | `{customer_id, direction, outcome: "completed"\|"failed"\|"transferred", duration_seconds, ended_reason, summary, tool_call_count}` |
| `notification.requested` | call-lifecycle / workflow / notification(alerts) | `{channel: "email"\|"sms", recipient, subject, body, template}` |
| `notification.sent` / `notification.failed` | notification | `{notification_id, channel, recipient, error?}` |
| `usage.recorded` | usage-metering | `{usage_record_id, source_key, usage_type: "voice_seconds"\|"tool_call", quantity, unit, unit_cost, total_cost, currency, rate_card_id}` (rated; money/quantity as decimal STRINGS; only succeeded tools are billable) |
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
| `artifact.stored` | call-lifecycle / api | `{artifact_id, kind: "transcript"\|"recording"\|"knowledge_document", storage_key, content_type, size_bytes}` |
| `alert.raised` | scheduler / dispatcher / api (alertmanager webhook) | `{alert_name, severity: "warning"\|"critical", message, details}` |

Failed call outcome: `ended_reason` in `{"customer-did-not-answer", "customer-busy", "voicemail", "error", "pipeline-error"}` or starts with `"error"` or `duration_seconds == 0` -> `"failed"`; `"assistant-forwarded-call"` -> `"transferred"`; else `"completed"`.

### Who consumes what

| Consumer group | Event types |
|---|---|
| audit-writer | all (terminal) |
| event-telemetry | all (terminal, metrics only) |
| call-lifecycle | `call.*`, `tool.succeeded`, `tool.failed` |
| usage-metering | `call.finalized`, `tool.succeeded`, `tool.failed` |
| billing | `usage.recorded` **only** |
| notification | `notification.requested`, `alert.raised` |
| workflow-engine | `commerce.*`, `campaign.created`, `payment.failed`, `call.finalized` (no-answer redial) |
| task-queue | `call_job.scheduled`, `call_job.deferred`, `call_job.failed` (only `will_retry=true`) |

## Call / job status values

`calls.status`: `queued -> ringing -> in_progress -> (forwarding) -> ended -> finalized`, or `failed`.
`call_jobs.status`: `pending -> claimed -> dialing -> dialed -> completed`, or `failed` (after `max_call_attempts`), `blocked` (do-not-call / consent), `pending` again when deferred.

## Shared interfaces (factories read `Settings`)

| Thing | Interface | Factory | Implementations |
|---|---|---|---|
| Event bus | `shared/events/event_bus.py::EventBus` | `create_event_bus` | Redis Streams (Pub/Sub adapter optional) |
| Task queue | `shared/task_queue/base.py::TaskQueue` | `create_task_queue` | `RedisTaskQueue` (sorted set), `InMemoryTaskQueue` (tests) |
| Voice | `services/call_dispatcher/voice_providers/base.py::VoiceProvider` | `create_voice_provider` | simulator, vapi |
| Commerce | `shared/commerce/base.py::CommerceProvider` | `create_commerce_provider` | `MockHttpCommerceProvider` (commerce-mock service), `InMemoryCommerceProvider` (tests) |
| Payment | `services/billing/payments/base.py::PaymentProvider` | `create_payment_provider` | `FakePaymentProvider` |
| Email | `services/notification_service/senders/base.py` | `create_notification_sender` | console, smtp |
| SMS | `services/notification_service/sms/base.py::SmsSender` | `create_sms_sender` | console, fake |
| Storage | `shared/storage/base.py::StorageProvider` | `create_storage_provider` | local filesystem, MinIO, GCS (optional, lazy import) |
| Embeddings | `shared/embeddings/base.py::EmbeddingProvider` | `create_embedding_provider` | `HashingEmbeddingProvider` (256 dims, local) |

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
- Tool names: `search_knowledge_base, get_customer_profile, get_call_history, create_support_ticket, schedule_callback, transfer_to_human, lookup_order, get_product_info, lookup_commerce_customer`.

## Correlating calls + tenant resolution (live path)

- Outbound: dispatcher INSERTs `calls` row first (tenant, direction `outbound`, status `queued`, `call_job_id`), passes `metadata: {"call_id": <our calls.id>, "dial_idempotency_key": <key>}` and the tenant's outbound phone number id. Provider id stored in `calls.provider_call_id`.
- Webhooks find our call by: `message.call.id` == `calls.provider_call_id`, else `message.call.metadata.call_id` == `calls.id`; tenant = that row's `tenant_id`. Else (inbound) tenant from `message.call.phoneNumber.number` / `message.call.phoneNumberId` via `tenant_phone_numbers` (unknown number -> 403/ignored, never default). Customer matched by `(tenant_id, customer.number)`.
- Request-type classification (diagram diamond "Request type?"): `tool-calls` -> **tool envelope** (gateway, synchronous); `assistant-request` / `transfer-destination-request` -> **live API lookup** (synchronous, cached config); `status-update` / `end-of-call-report` / others -> **call envelope** (inbox + outbox, ack after commit); commerce + payment webhooks -> **business envelope**.

## Vapi webhook format (`POST /webhooks/vapi`)

Header `X-Vapi-Secret`. Body `{"message": {...}}`; `message.call = {"id", "type": "inboundPhoneCall"|"outboundPhoneCall", "customer": {"number", "name"?}, "phoneNumber": {"id", "number"}?, "phoneNumberId"?, "metadata": {"call_id"?}}`.

| `message.type` | Extra fields | API response |
|---|---|---|
| `assistant-request` | - | `{"assistant": build_assistant(...)}` from the tenant's active default config (cached) |
| `status-update` | `status`: `queued\|ringing\|in-progress\|forwarding\|ended`, `destination?: {"number"}` | `{"ok": true}` |
| `tool-calls` | `toolCallList: [{"id", "type": "function", "function": {"name", "arguments"}}]` | `{"results": [{"toolCallId", "result": "<json string>"}]}` or `{"toolCallId", "error"}` |
| `transfer-destination-request` | - | `{"destination": {"type": "number", "number": "<approved E.164>", "message": "..."}}` or `{"error": "..."}` |
| `end-of-call-report` | `endedReason`, `startedAt`, `endedAt`, `durationSeconds`, `summary`, `transcript`, `recordingUrl`, `messages` | `{"ok": true}` |
| others | - | inbox only, `{"ok": true}` |

Dedupe key: `f"{call.id}:{type}:{status or ''}:{timestamp}"`, tools `f"{call.id}:tool:{toolCall.id}"`.

## Commerce webhooks (`POST /webhooks/commerce`)

Header `X-Commerce-Signature: sha256=<hex hmac of raw body with COMMERCE_WEBHOOK_SECRET>`. Body
`{"event_id", "type": "order.delayed"|"refund.requested"|"order.shipped", "store_id", "occurred_at", "data": {"order_id", "customer_phone", "customer_name"?, ...}}`.
Tenant from `tenant_integrations(provider='commerce', external_account_id=store_id)`. Inbox dedupe key `commerce:{event_id}`. Response `202 {"accepted": true}` after commit.

## Payment webhooks (`POST /webhooks/payments`)

Header `X-Payment-Signature: sha256=<hmac with PAYMENT_WEBHOOK_SECRET>`. Body `{"event_id", "type": "payment.succeeded"|"payment.failed", "account_id", "data": {"provider_payment_id", "error"?}}`. Tenant from `tenant_integrations(provider='payment')`.

## Alertmanager webhook (`POST /webhooks/alertmanager`)

Header `Authorization: Bearer <INTERNAL_API_TOKEN>`. Standard Alertmanager v4 payload -> one `alert.raised` per firing alert (tenant = label `tenant_id` or acme platform tenant).

## Voice simulator API (port 8100)

- `POST /calls` body `{"call_id", "customer_phone", "customer_name", "assistant", "metadata": {"call_id", "dial_idempotency_key"}, "phone_number_id", "scenario": "happy"|"no_answer"|"needs_ticket"|"transfer"|"order_status"}` -> `{"id", "status": "queued"}`. Same `dial_idempotency_key` twice -> returns the SAME call (no second dial).
- `GET /calls?dial_idempotency_key=<key>` -> `{"calls": [{"id", "status", "metadata"}]}` (dial reconciliation).
- `POST /simulate/inbound` body `{"customer_phone", "to_phone_number"?: "+15550000001", "scenario"?, "order_id"?}`.
- `GET /health/live`, `GET /metrics`.

## Commerce mock API (port 8130)

`GET /stores/{store_id}/orders/{order_id}`, `GET /stores/{store_id}/products/{product_id}`, `GET /stores/{store_id}/products?query=`, `GET /stores/{store_id}/customers?phone=`.
`POST /simulate/{order-delayed|refund-requested|order-shipped}` body `{"store_id", "customer_phone", "order_id"?}` -> sends a signed commerce webhook to the api, returns `{"event_id", "api_status"}`. Also `POST /stores/{store_id}/customers`.

## API (port 8010)

Auth for `/api/*`: header `X-Api-Key: <tenant key>` (tenant scope), or platform `X-Admin-Key` + `X-Tenant-Id`.
Platform-only (`X-Admin-Key`): `POST/GET /api/tenants`, `POST /api/tenants/{id}/api-keys`, `GET /api/dead-letters`, `POST /api/dead-letters/{id}/replay`.
Tenant scoped: `POST/GET /customers`, `GET /customers/{id}`, `PATCH /customers/{id}/consent`, `GET /customers/{id}/calls`,
`POST/GET /agent-configs`, `GET /agent-configs/{id}`, `PUT /agent-configs/{id}` (new version), `POST /agent-configs/{id}/activate`, `GET /agent-configs/{id}/versions`,
`POST/GET /knowledge-articles`, `POST /knowledge-articles/upload` (multipart, stored in storage),
`POST/GET /call-jobs` (`?campaign_id=`), `POST /knowledge-articles/reindex`, `POST/GET /campaigns`, `GET /campaigns/{id}`,
`GET /calls`, `GET /calls/{id}`, `GET /calls/{id}/timeline`, `GET /calls/{id}/artifacts`, `GET /calls/{id}/transfers`,
`GET /tickets`, `GET /notifications`, `GET /usage/summary`, `GET /invoices`, `GET /invoices/{id}`, `GET /payments`,
`GET/PUT /tool-permissions`, `GET/POST /transfer-destinations`.
UI: `GET /dashboard` (static page; key typed by user, kept in browser memory only).
Public: `GET /health/live`, `GET /health/ready`, `GET /metrics`. Webhooks: `/webhooks/vapi`, `/webhooks/commerce`, `/webhooks/payments`, `/webhooks/alertmanager`.

## Scheduler jobs (`services/scheduler`, `POST /jobs/{name}/run`, header `X-Internal-Token`)

| Job | Every | Kind | What |
|---|---|---|---|
| `recover_stuck_jobs` | 60s | HTTP -> dispatcher `/jobs/recover-stuck-jobs` | claimed jobs older than `stuck_job_minutes` back to pending + re-schedule |
| `reconcile_dials` | 60s | HTTP -> dispatcher `/jobs/reconcile-dials` | `dialing` jobs: ask provider by idempotency key; link call or redial |
| `reconcile_calls` | 60s | HTTP -> dispatcher `/jobs/reconcile-calls` | calls stuck ringing/in_progress > `missed_webhook_minutes` -> `call.failed` |
| `sweep_stuck_tools` | 60s | local SQL | `tool_invocations` `requested` > `stuck_tool_minutes` -> `failed` + `tool.failed` |
| `requeue_overdue_jobs` | 120s | local SQL | `pending` jobs overdue > 2 min -> emit `call_job.scheduled` again (task re-delivery safety net) |
| `dead_letter_alerts` | 60s | local SQL | unreplayed dead letters >= threshold -> `alert.raised` (once per new batch) + gauge |
| `retention_cleanup` | 1h | local SQL | audit_log / inbox / processed_events / artifacts past tenant retention |
| `close_billing_period` | 1h | HTTP -> billing `/jobs/close-billing-period` | finalize ended periods, charge invoices |
| `reconcile_payments` | 5m | HTTP -> billing `/jobs/reconcile-payments` | retry `pending` payments with the same idempotency key |

`POST /jobs/close-billing-period` body `{"force_current_period": bool}`. "Run now" (`POST /jobs/{name}/run`) accepts an optional body `{"http_body": {...}}` that replaces an HTTP job's JSON body for that one run (demo: `close_billing_period` with `{"http_body": {"force_current_period": true}}`). `GET /jobs` lists the cron table + last runs.

## Dead-letter replay

`POST /api/dead-letters/{id}/replay` (platform admin): consumer dead letters are re-published to the bus; `outbox-relay` dead letters (quarantined poison rows) reset the outbox row so the relay publishes it again (only publisher stays the relay). Response has `replay_method: "republished"|"outbox_reset"`; 422 = envelope unreadable, 409 = outbox row gone/already published.

## Batch 2: real provider adapters, reliability, accounts (added after the first build)

| Area | Contract |
|---|---|
| Consumer retries | Non-blocking. A failed event is NOT retried inline: it stays pending in the consumer group; a reclaim step re-delivers it after `consumer_retry_base_seconds * 2^(deliveries-1)`; once deliveries exceed 1 + `consumer_max_retries` it is dead-lettered + acked. New messages keep flowing meanwhile. EventBus gains `list_pending(group, count) -> list[PendingMessage{message_id, idle_ms, delivery_count}]` and `claim_messages(group, consumer, message_ids, min_idle_ms) -> list[ReceivedMessage]`, plus `stream_health() -> list[GroupHealth{group, lag, pending}]` and `trim_acknowledged() -> int`. |
| Stream trimming | `publish` no longer uses MAXLEN. Scheduler job `trim_event_stream` (60s) trims only entries every group has read AND acked (`XTRIM MINID`). Gauges `event_consumer_lag{group}`, `event_consumer_pending{group}` (scheduler job `event_stream_health`, 15s). Alert `ConsumerLagHigh` (> `consumer_lag_alert_threshold` for 5m), `ConsumerPendingStuck`. |
| No-answer redial | workflow-engine consumes `call.finalized`; outbound + outcome failed + ended_reason in {customer-did-not-answer, customer-busy, voicemail} + redial_number < `max_no_answer_redials` -> new job via `schedule_call_job` (idempotency `redial:{call_id}`, scheduled_at now + `no_answer_redial_delay_seconds * (redial_number+1)`). Migration 013 adds `call_jobs.redial_of_job_id`, `call_jobs.redial_number`. `call.finalized` payload adds `call_job_id`. |
| Recordings | simulator end-of-call-report `recordingUrl` = `http://voice-simulator:8100/recordings/{provider_call_id}.wav` (serves a small real WAV). call-lifecycle downloads only from `recording_allowed_hosts`, max `recording_max_bytes`, stores at `tenants/<t>/calls/<id>/recording.wav`, artifact kind `recording`. |
| Embeddings | `embedding-service` (port 8140): `POST /v1/embeddings` (OpenAI wire format, Bearer key), model `sentence-transformers/all-MiniLM-L6-v2` (384 dims, fastembed/ONNX, baked into the image). `OpenAIEmbeddingProvider(base_url=openai_base_url)` is the adapter used by the stack; real OpenAI = change base URL/key/model. Migration 012: `knowledge_chunks.embedding vector(384)` + `embedding_model` column; chunks re-embedded at start-up when the model changed. Hashing provider kept for tests/offline (also 384 dims via setting). |
| Payments | `StripePaymentProvider` (`payment_provider=stripe`): `POST {stripe_api_base}/v1/payment_intents` form-encoded, `Idempotency-Key` header, Bearer `stripe_api_key`; runs against stripe-mock. Fake provider kept for tests. |
| SMS | `TwilioSmsSender` (`sms_provider=twilio`): `POST {twilio_api_base}/2010-04-01/Accounts/{sid}/Messages.json` form `To, From, Body`, HTTP Basic auth. `sms-gateway-mock` (port 8150) implements that endpoint + `GET .../Messages.json` list (used by demo). |
| Email | `NOTIFICATION_PROVIDER=smtp` against Mailpit (SMTP 1025, inbox UI/API 8025: `GET http://localhost:8025/api/v1/messages`). |
| GCP adapters | `docker compose --profile emulators up -d` starts fake-gcs (4443) + Pub/Sub emulator (8085). `tests/integration/test_gcp_adapters.py` runs `GcsStorageProvider` and `PubSubEventBus` against them (skips if unreachable). Optional deps in `requirements-gcp.txt`. |
| Accounts / JWT | Migration 014: `users(id, tenant_id, email UNIQUE per tenant, password_hash (scrypt), role 'owner'\|'admin'\|'viewer', active, created_at)`, seeded `owner@acme.example` / `owner@globex.example` (dev password `change-me-now`). `POST /api/auth/login {tenant_slug, email, password}` -> `{access_token, token_type: "bearer", expires_in}` (HS256 JWT: sub, tenant_id, role, exp). `require_tenant` also accepts `Authorization: Bearer <jwt>`; `TenantContext` gains `role` ("api_key" callers = admin). Viewers may only GET (`require_writer` dependency on writes). `POST/GET /api/users` (owner/admin). Dashboard has a login form. |
