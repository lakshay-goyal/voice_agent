# Architecture review: Voice Agent vs. "AI Commerce Agent Platform — Event-driven HLD"

This review compares the **original code** (the one-hour first version, before the completion work) with the
architecture diagram `Untitled-2026-09-14-2344.excalidraw.svg`. It then records where the **completed code** implements
each part. The integration contract is `docs/CONTRACTS.md`.

The document has six parts:

1. **Traceability matrix.** Every label in the diagram: the original state, and the files that implement it now.
2. **Code-quality findings** in the original code, with `file:line`, severity, failure scenario, fix and current status.
3. **Gap plan.** The order the work was built in.
4. **Intentional simplifications.** Local stand-ins for Google Cloud products and "Provider TBD" items.
5. **Verification.** What was run and what it showed.
6. **Known remaining limitations.**

### How to read paths

- Paths are relative to `services/` unless they start with `shared/`, `db/`, `infra/`, `scripts/`, `tests/` or `docker-compose.yml`.
  For example, `api_service/tools/gateway.py` means `services/api_service/tools/gateway.py`.
- `m002` … `m011` mean the migration files:
  - `m002` = `db/migrations/002_multi_tenancy.sql`
  - `m003` = `003_agent_configs_campaigns.sql`
  - `m004` = `004_rag_tools.sql`
  - `m006` = `006_dispatch.sql`
  - `m007` = `007_scheduler_reliability.sql`
  - `m008` = `008_billing.sql`
  - `m009` = `009_transfers.sql`
  - `m011` = `011_storage_artifacts.sql`
- Numbers 005 (commerce) and 010 (observability) were reserved but **not needed**: those features add no tables.
- **Before** is the state of the original snapshot: **implemented**, **partial** or **missing**.
- **After** lists the files in the current repo. Every path was checked with `ls`/`grep`.

---

## 1. Traceability matrix

The diagram has 127 text labels. Labels that sit on separate lines of one box are combined into one row. Each note
sentence that states a rule gets its own row, and so does each arrow label. That gives **124 rows**.

**Totals.** Before: implemented 47, partial 44, missing 32, n/a 1 (legend). **After: all 124 rows implemented.** Rows
that use a local stand-in say "implemented (simplified: …)"; section 4 explains each stand-in.

### 1a. Boxes, ellipses and the diamond

| # | Diagram element | Kind | Before (original code) | After | Notes |
|---|---|---|---|---|---|
| 1 | Business dashboard — Campaigns / tenant admin | box | **partial**: admin REST only (`api_service/admin/`, `customers/`, `call_jobs/`, `calls/`). No tenants, campaigns or UI | implemented (simplified: one static page): `api_service/dashboard/routes.py` + `dashboard/static/dashboard.html`, `api_service/campaigns/`, `api_service/tenants/`, `m003` (`campaigns`, `campaign_audience`) | The API key is typed into the page and kept in browser memory only |
| 2 | Cloud Scheduler — Cron / recovery | box | **partial**: timer inside the dispatcher loop (`call_dispatcher/recovery.py:36-44`) | implemented (simplified: asyncio service instead of Cloud Scheduler): `scheduler/` (`runner.py`, `routes.py` `POST /jobs/{name}/run`, `jobs/registry.py`, `jobs/http_job.py`, `jobs/*.py`), `m007` (`scheduled_job_runs`) | 9 named jobs, see CONTRACTS "Scheduler jobs" |
| 3 | Cloud Tasks — Delayed outbound commands | box | **missing**: the dispatcher polled `call_jobs` (`call_dispatcher/dispatcher.py:71-80`) | implemented (simplified: Redis sorted set): `shared/task_queue/` (`base.py`, `redis_queue.py`, `in_memory_queue.py`, `factory.py`), `task_queue/` (`consumer.py`, `worker.py`, `delivery.py`, `commands.py`) | Task id `dial:{job}:{scheduled_at}` makes enqueueing idempotent |
| 4 | Call Dispatcher — Eligibility / atomic claim | box | **partial**: atomic claim (`call_dispatcher/job_repository.py:21-50`). No eligibility, no dial idempotency | implemented: `call_dispatcher/` (`routes.py` `POST /tasks/dial-call-job`, `dispatcher.py`, `eligibility.py`, `repository.py`, `reconciliation.py`, `job_events.py`), `m006` (`dial_attempts`, `dial_idempotency_key`, `dispatch_quota_alerts`) | — |
| 5 | Customer — Phone / voice | ellipse | **implemented** (simulated): `voice_simulator/` | implemented (simplified: simulated caller): `voice_simulator/` (`routes.py`, `phone_lines.py`, `scenarios/transfer.py`, `scenarios/order_status.py`) | External actor |
| 6 | Human support — Approved destination | ellipse | **missing**: `transfer_to_human` only e-mailed support | implemented: `api_service/transfers/` (`service.py`, `routes.py`), `api_service/webhooks/live_lookup.py`, `m009` (`transfer_destinations`, `call_transfers`) | Only numbers on the tenant's approved list are returned |
| 7 | Agent Configuration — Prompts / tools / voice | box | **partial**: global table, edited in place | implemented: `api_service/agent_configs/` (`service.py`, `cache.py`, `routes.py`), `m003` (`agent_config_versions`, `agent_configs.version`) | TTL = `config_cache_seconds` |
| 8 | Secure Tool Gateway — RAG / commerce / actions; Authorize + execute | box | **partial**: execute + `tool.*` capture only (`api_service/tools/gateway.py`) | implemented: `api_service/tools/` (`gateway.py`, `authorization.py`, `lookup_order.py`, `get_product_info.py`, `lookup_commerce_customer.py`, `commerce_tool_support.py`), `api_service/tool_permissions/`, `shared/embeddings/`, `m004` (`tenant_tool_permissions`, `knowledge_chunks`, `support_tickets.tool_invocation_id`) | A denied tool returns `tool.failed` `not_authorized` |
| 9 | Request type? | diamond | **partial**: only tool-calls vs. everything else (`handlers.py:51-53`) | implemented: `api_service/webhooks/classifier.py` (tool / live lookup / call envelope), business webhooks on their own routes | `tests/test_webhook_classifier.py` |
| 10 | Application API — Tenant auth / Vapi ingress; Live response / event capture | box | **partial**: one admin key (`dependencies.py:42-46`) | implemented: `api_service/dependencies.py` (`require_tenant`, `require_platform_admin`), `api_service/tenants/`, `shared/tenancy.py`, `m002` (`tenant_api_keys`, sha256) | `tests/test_api_auth.py` |
| 11 | Vapi Voice Runtime — Inbound / outbound; Assistant + telephony | box | **partial**: one global phone number id | implemented (simplified: simulator by default, Vapi selectable): `call_dispatcher/voice_providers/`, `shared/voice/assistant_builder.py`, `m002` (`tenant_phone_numbers`) | `VOICE_PROVIDER=vapi` places real calls |
| 12 | Commerce / CRM APIs — Orders / products / customers | box | **missing** | implemented (simplified: mock store): `shared/commerce/` (`base.py`, `mock_http_provider.py`, `in_memory_provider.py`, `factory.py`, `store_lookup.py`), `commerce_mock/` (`routes.py`, `store_data.py`, `webhook_sender.py`) | No tables needed (no 005) |
| 13 | tool.requested | ellipse | **implemented**: `gateway.py:151-164` | implemented: `api_service/tools/gateway.py` (+ `tenant_id`) | — |
| 14 | tool.succeeded / failed | ellipse | **implemented**: `gateway.py:166-184` | implemented: `api_service/tools/gateway.py`, `scheduler/jobs/sweep_stuck_tools.py` | — |
| 15 | call.received / started | ellipse | **implemented**: `call_resolver.py:68-80`, `handlers.py:110-122` | implemented: `api_service/webhooks/call_resolver.py`, `call_envelope.py` | — |
| 16 | call.ended / failed | ellipse | **implemented** | implemented: `api_service/webhooks/call_envelope.py`, `call_dispatcher/dispatcher.py`, `call_dispatcher/reconciliation.py` | — |
| 17 | transfer / report | ellipse | **partial**: `call.transfer_requested` only | implemented: `api_service/transfers/service.py`, `webhooks/call_envelope.py` (`forwarding` → `call.transferred`), `call_lifecycle/consumer.py` | — |
| 18 | commerce.* | ellipse | **missing** | implemented: `api_service/commerce_webhooks/` (`routes.py`, `normalizer.py`, `service.py`) | — |
| 19 | payment.* / config.* | ellipse | **missing** | implemented: `billing/payments/settlement.py`, `api_service/payments/`, `api_service/agent_configs/service.py` | — |
| 20 | Cloud Storage — Knowledge / call artifacts | box | **missing**: only `calls.recording_url` | implemented (simplified: SeaweedFS S3 instead of GCS): `shared/storage/` (`base.py`, `local_provider.py`, `minio_provider.py` = generic S3 client, `gcs_provider.py`, `factory.py`), compose `object-storage` (`chrislusf/seaweedfs:3.80`, `infra/object-storage/s3.json`), `m011` (`call_artifacts`) | Keys start with `tenants/<tenant_id>/` |
| 21 | Webhook / Event Normalizer — Verify, map tenant, correlate; Deduplicate / redact | box | **partial**: map tenant missing | implemented: `api_service/webhooks/` (`normalizer.py`, `tenant_resolver.py`, `call_resolver.py`, `call_envelope.py`, `tool_envelope.py`, `inbox.py`), `shared/security/signatures.py` | `tests/test_tenant_resolver.py`, `tests/test_signatures.py` |
| 22 | PostgreSQL + pgvector — Raw event inbox / outbox; Audit, calls, usage, billing | box | **partial**: no pgvector, billing or tenant | implemented: `pgvector/pgvector:pg16` (`docker-compose.yml`), `m002`–`m011` (`CREATE EXTENSION vector` in `m004`) | — |
| 23 | Event Processing — Outbox relay / workflow handlers; Retries / reconciliation | box | **partial**: outbox relay only | implemented: `outbox_relay/` (`relay.py`, `quarantine.py`), `workflow_engine/` (`commerce_workflows.py`, `campaign_workflows.py`, `billing_workflows.py`), `call_dispatcher/reconciliation.py`, `m007` | — |
| 24 | Cloud Pub/Sub — Domain events / subscriptions; Dead-letter routing | box | **implemented** (Redis Streams) | implemented (simplified: Redis Streams): `shared/events/event_bus.py`, `shared/events/base_consumer.py`; Pub/Sub adapter `shared/events/pubsub_event_bus.py` (not run) | — |
| 25 | Audit Log Writer — All accepted domain events | box | **implemented**, no tenant/retention | implemented: `audit_writer/`, `scheduler/jobs/retention_cleanup.py` | `tests/test_audit_terminal.py` |
| 26 | Call Lifecycle Manager — State / finalization | box | **implemented** | implemented: `call_lifecycle/` (`consumer.py`, `finalizer.py`, `artifacts/archiver.py`) | — |
| 27 | Usage Metering — Voice + tool usage ledger | box | **implemented**, global rate card | implemented: `usage_metering/` (`consumer.py`, `rate_card.py`, `pricing.py`), `m008` (`rate_cards`, `usage_records.rate_card_id/currency/unit`) | — |
| 28 | Billing — Rated usage / invoices | box | **missing** | implemented: `billing/` (`consumer.py`, `invoicing.py`, `periods.py`, `invoice_totals.py`, `routes.py`), `api_service/billing/`, `m008` (`invoices`, `billing_line_items`, `payments`) | — |
| 29 | Notification Module — Summaries / alerts | box | **partial**: e-mail only, SMS printed | implemented: `notification_service/` (`consumer.py`, `channel_router.py`, `delivery.py`, `alerts/templates.py`), `m011` (`notifications.template`, `source_event_type`) | — |
| 30 | Observability — Logs / traces / alerts | box | **partial**: no alerts, Alertmanager or Grafana | implemented: `infra/prometheus/alert_rules.yml`, `infra/alertmanager/alertmanager.yml`, `infra/grafana/` (provisioning + `dashboards/voice_agent_overview.json`), `event_telemetry/`, `api_service/alerts/` | No tables needed (no 010) |
| 31 | Shared DB commit — Idempotent consumer transaction; State + outbox | box | **implemented**: `base_consumer.py:143-158`, `outbox.py` | implemented: `shared/events/base_consumer.py`, `shared/events/outbox.py` (`MissingTenantError`) | — |
| 32 | call.finalized | ellipse | **implemented** | implemented: `call_lifecycle/finalizer.py` | — |
| 33 | notification.requested | ellipse | **implemented** | implemented: `call_lifecycle/finalizer.py`, `workflow_engine/billing_workflows.py` | — |
| 34 | usage.recorded | ellipse | **implemented** (thin payload) | implemented: `usage_metering/consumer.py` (full rated payload) | — |
| 35 | Payment provider — Provider TBD | ellipse | **missing** | implemented (simplified: fake, provider TBD): `billing/payments/` (`base.py`, `fake_provider.py`, `factory.py`, `settlement.py`, `status.py`), `api_service/payments/` | — |
| 36 | Email / SMS provider — Provider TBD | ellipse | **partial**: SMS printed via the e-mail console sender | implemented (simplified: console/fake SMS, provider TBD): `notification_service/senders/`, `notification_service/sms/` (`base.py`, `console_sender.py`, `fake_sender.py`, `factory.py`) | — |

### 1b. Title, lanes and legend

| # | Diagram element | Kind | Before | After | Notes |
|---|---|---|---|---|---|
| 37 | Title "AI Commerce Agent Platform — Event-driven HLD" | note | **partial**: no commerce | implemented: rows 12, 18, 23 | — |
| 38 | "Vapi + Google Cloud \| Multi-tenant \| Live request path and durable domain events" | note | **partial**: not multi-tenant | implemented (simplified: local GCP stand-ins): `m002`, `shared/tenancy.py`, `tests/test_tenant_isolation.py` | — |
| 39 | Lane 01 / Call initiation & live requests | note | **partial** | implemented: rows 1–12 | — |
| 40 | Lane 02 / Capture every material call, tool & business event | note | **partial** | implemented: `shared/events/event_types.py` (call, tool, commerce, payment, config, campaign, invoice, artifact and alert events) | — |
| 41 | Lane 03 / Event subscribers — independent consumer transactions | note | **partial** | implemented: 8 consumer groups (audit, event-telemetry, lifecycle, metering, billing, notification, workflow-engine, task-queue) | — |
| 42 | LEGEND (rectangle / ellipse / diamond / dashed = async / dotted = telemetry) | note | n/a | implemented: async = outbox → `EventBus`; telemetry = OTel + Prometheus | Notation only |

### 1c. Note rules

| # | Diagram element (rule) | Kind | Before | After | Notes |
|---|---|---|---|---|---|
| 43 | EVENT CONTRACT: event_id, call_id, tool_invocation_id, correlation_id, causation_id, event type, occurred_at | note | **implemented** | implemented: `shared/events/domain_event.py` | — |
| 44 | EVENT CONTRACT: tenant_id | note | **missing** | implemented: `shared/events/domain_event.py`, `shared/events/outbox.py` | — |
| 45 | EVENT CONTRACT: schema version | note | **partial** | implemented: `schema_version` 2 + `upgrade_envelope()` in `shared/events/domain_event.py` | — |
| 46 | Capture tool.requested before execution and tool.succeeded / failed after completion | note | **implemented** | implemented: `api_service/tools/gateway.py`, `scheduler/jobs/sweep_stuck_tools.py` | — |
| 47 | Persist results and side-effect idempotency | note | **partial** | implemented: `create_support_ticket.py` (unique `tool_invocation_id`, `m004`), `schedule_callback.py` (`build_callback_idempotency_key`), `transfer_to_human.py` | — |
| 48 | Return live result directly to Vapi | note | **implemented** | implemented: `api_service/tools/gateway.py`, `api_service/webhooks/handlers.py` | — |
| 49 | Normalize authenticated webhooks and tool records | note | **partial**: Vapi only | implemented: `webhooks/normalizer.py`, `commerce_webhooks/normalizer.py`, `api_service/payments/`, `api_service/alerts/`, `shared/security/signatures.py` | — |
| 50 | Acknowledge async webhooks after durable commit | note | **implemented** | implemented: `webhooks/handlers.py`, `commerce_webhooks/service.py` (202 after commit), `payments/service.py` | — |
| 51 | Outbox relay publishes | note | **implemented** | implemented: `outbox_relay/relay.py` | — |
| 52 | Consumers deduplicate before commit/ack | note | **implemented** | implemented: `shared/events/base_consumer.py` (`processed_events`) | — |
| 53 | Lifecycle emits call.finalized / notification.requested | note | **implemented** | implemented: `call_lifecycle/finalizer.py` | — |
| 54 | Metering rates unique billable units and emits usage.recorded | note | **implemented** | implemented: `usage_metering/consumer.py`, `usage_metering/repository.py` | — |
| 55 | Billing consumes only rated usage | note | **missing** | implemented: `billing/consumer.py` (interested in `usage.recorded` only) | — |
| 56 | Avoid counting calls twice | note | **partial** | implemented: unique `source_key` (metering) + line items unique per usage record (`m008`) | — |
| 57 | All consumer writes (incl. billing / notification status) use the same PostgreSQL | note | **implemented** | implemented: `billing/repository.py`, `notification_service/repository.py` | — |
| 58 | Audit stores every accepted event | note | **implemented** | implemented: `audit_writer/consumer.py` | — |
| 59 | Redact secrets / customer PII | note | **partial** | implemented: `shared/security/redaction.py` (audit, inbox, console senders mask PII), `tests/test_redaction.py` | Dead-letter envelopes are still unmasked (F14) |
| 60 | Apply retention controls | note | **missing** | implemented: `scheduler/jobs/retention_cleanup.py` (`tenants.retention_days`, `m002`) | Stored objects are not deleted (section 6) |
| 61 | Audit is an idempotent terminal consumer: writing an audit row does not emit another audit event | note | **implemented** | implemented: `audit_writer/consumer.py`, `tests/test_audit_terminal.py` | — |
| 62 | Operational telemetry is separate from the business audit ledger | note | **implemented** | implemented: `event_telemetry/` (metrics only) | — |
| 63 | SCHEDULING: Event Processing turns commerce events into call jobs via the application scheduling interface | note | **missing** | implemented: `workflow_engine/commerce_workflows.py` → `shared/scheduling/call_scheduler.py::schedule_call_job` | — |
| 64 | SCHEDULING: Cloud Scheduler runs cron / repair | note | **partial** | implemented (simplified): `scheduler/` | — |
| 65 | SCHEDULING: Cloud Tasks delivers commands | note | **missing** | implemented (simplified): `task_queue/delivery.py` → `call_dispatcher/routes.py` | — |
| 66 | LIVE: Resolve tenant from trusted number / call mapping | note | **missing** | implemented: `api_service/webhooks/tenant_resolver.py` | — |
| 67 | LIVE: Load assistant config quickly | note | **partial** | implemented: `api_service/agent_configs/cache.py`, `webhooks/live_lookup.py` | — |
| 68 | LIVE: Tool requests are synchronous | note | **implemented** | implemented: `webhooks/tool_envelope.py`, `tools/gateway.py` | — |
| 69 | LIVE: Never wait for Pub/Sub, billing or notification delivery | note | **implemented** | implemented: the live path writes only the outbox | — |
| 70 | RELIABILITY: At-least-once delivery | note | **implemented** | implemented: `outbox_relay/relay.py`, `shared/events/base_consumer.py` (XAUTOCLAIM) | — |
| 71 | RELIABILITY: Idempotent inbox/outbox | note | **implemented** | implemented: `webhooks/inbox.py`, `shared/events/outbox.py` | — |
| 72 | RELIABILITY: Retry / DLQ / replay | note | **partial** | implemented: `outbox_relay/quarantine.py`, `scheduler/jobs/dead_letter_alerts.py`, `api_service/admin/service.py` (replay), `tests/test_admin_dead_letter_replay.py` | — |
| 73 | RELIABILITY: Reconciliation of missed webhooks | note | **partial** | implemented (simplified: timeout only, no provider status poll): `call_dispatcher/reconciliation.py::reconcile_calls` | — |
| 74 | RELIABILITY: Reconciliation of uncertain dial outcomes | note | **missing** | implemented: `call_dispatcher/reconciliation.py::reconcile_dials`, `voice_simulator/call_registry.py`, `m006` | — |
| 75 | RELIABILITY: Enforce consent | note | **missing** | implemented: `call_dispatcher/eligibility.py` (`do_not_call`, `consent_status` from `m002`) | — |
| 76 | RELIABILITY: Enforce quotas | note | **missing** | implemented: `call_dispatcher/eligibility.py`, `m006` (`dispatch_quota_alerts`) | — |
| 77 | RELIABILITY: Enforce tenant scope | note | **missing** | implemented: `tenant_id` filters in every repository, `tests/test_tenant_isolation.py` | — |
| 78 | OPERATIONS: All modules emit telemetry | note | **partial** | implemented: `shared/worker_runner.py` (`/health/live`, `/health/ready`), a `metrics.py` in every service | — |
| 79 | OPERATIONS: Observability consumes event metrics as well | note | **partial** | implemented: `event_telemetry/consumer.py` | — |
| 80 | OPERATIONS: Payment / SMS providers remain TBD | note | **missing** | implemented (simplified: fakes behind factories): rows 35–36 | — |
| 81 | OPERATIONS: Rate card remains TBD | note | **partial** | implemented (simplified: demo prices): `usage_metering/rate_card.py`, `m008` `rate_cards` | — |
| 82 | OPERATIONS: SLOs remain TBD | note | **missing** | implemented (simplified: draft thresholds): `infra/prometheus/alert_rules.yml` (10 rules) | — |
| 83 | Provider webhooks (including commerce and payments) enter the Application API | note | **partial** | implemented: `webhooks/routes.py`, `commerce_webhooks/routes.py`, `payments/routes.py`, `alerts/routes.py` | — |
| 84 | Artifact upload/download is performed by application code | note | **missing** | implemented: `call_lifecycle/artifacts/archiver.py`, `api_service/knowledge/service.py`, `api_service/artifacts/` | — |
| 85 | The database stores references | note | **partial** | implemented: `call_artifacts.storage_key` (`m011`), `knowledge_articles.storage_key` (`m004`) | — |

### 1d. Arrow labels

| # | Diagram element (arrow) | Kind | Before | After | Notes |
|---|---|---|---|---|---|
| 86 | Admin API (dashboard → Application API) | arrow | **partial** | implemented: `api_service/dashboard/`, tenant-scoped `/api/*` routes | — |
| 87 | Cron trigger (Cloud Scheduler → Event Processing / dispatcher) | arrow | **partial** | implemented: `scheduler/jobs/http_job.py` → `call_dispatcher/routes.py`, `billing/routes.py` (`X-Internal-Token`) | — |
| 88 | Enqueue job (→ Cloud Tasks) | arrow | **missing** | implemented: `task_queue/consumer.py` | — |
| 89 | Scheduled HTTP (Cloud Tasks → Call Dispatcher) | arrow | **missing** | implemented: `task_queue/delivery.py` → `POST /tasks/dial-call-job` | — |
| 90 | Create call (Dispatcher → Vapi) | arrow | **implemented** | implemented: `call_dispatcher/voice_providers/` (+ `dial_idempotency_key`) | — |
| 91 | Inbound / outbound (Customer ↔ Vapi) | arrow | **implemented** (simulator) | implemented (simplified: simulator): `voice_simulator/routes.py`, `phone_lines.py` | — |
| 92 | PSTN | arrow | **implemented** (simulated) | implemented (simplified: simulated, no telephony locally) | — |
| 93 | Transfer (Vapi → Human support) | arrow | **missing** | implemented: `webhooks/live_lookup.py`, `voice_simulator/scenarios/transfer.py` | Demo forwards to +15559990001 |
| 94 | Request / response (Vapi ↔ Application API) | arrow | **implemented** | implemented: `api_service/webhooks/routes.py` | — |
| 95 | Classify (API → Request type?) | arrow | **partial** | implemented: `webhooks/classifier.py` | — |
| 96 | Tool request (diamond → Tool Gateway) | arrow | **implemented** | implemented: `webhooks/tool_envelope.py` | — |
| 97 | Assistant selection (diamond → Agent Configuration) | arrow | **partial** | implemented: `webhooks/live_lookup.py` + `agent_configs/cache.py` | — |
| 98 | Live API lookup (Tool Gateway → Commerce / CRM APIs) | arrow | **missing** | implemented: `tools/lookup_order.py` etc. → `shared/commerce/mock_http_provider.py` | — |
| 99 | Capture request / result (Tool Gateway → tool.* events) | arrow | **implemented** | implemented: `tools/gateway.py` | — |
| 100 | Call webhooks (diamond → Normalizer) | arrow | **implemented** | implemented: `webhooks/call_envelope.py` | — |
| 101 | Other provider events (→ Normalizer, business) | arrow | **missing** | implemented: `commerce_webhooks/`, `payments/`, `alerts/` | — |
| 102 | Tool envelope | arrow | **partial** | implemented: `webhooks/tool_envelope.py` | — |
| 103 | Call envelope | arrow | **partial** | implemented: `webhooks/call_envelope.py` | — |
| 104 | Business envelope | arrow | **missing** | implemented: `commerce_webhooks/normalizer.py`, `payments/service.py` | — |
| 105 | Commit inbox + outbox (Normalizer → PostgreSQL) | arrow | **implemented** | implemented: `webhooks/inbox.py` (`save_to_inbox` with tenant) + `shared/events/outbox.py` | — |
| 106 | Read durable outbox (Event Processing → PostgreSQL) | arrow | **implemented** | implemented: `outbox_relay/relay.py` | — |
| 107 | Publish after commit (Event Processing → Pub/Sub) | arrow | **implemented** | implemented (simplified: Redis Streams): `outbox_relay/relay.py` | — |
| 108 | Tenant-scoped RAG / state (Tool Gateway → PostgreSQL) | arrow | **partial**: full-text, not tenant-scoped | implemented (simplified: hashing embeddings): `knowledge/repository.py` (pgvector `<=>` + `tenant_id`), `knowledge/chunking.py`, `shared/embeddings/hashing_provider.py`, `m004` `knowledge_chunks` | — |
| 109 | Artifact references (Cloud Storage ↔ PostgreSQL) | arrow | **missing** | implemented: `m011` `call_artifacts`, `api_service/artifacts/repository.py` | — |
| 110 | Atomic job claim (Dispatcher → PostgreSQL) | arrow | **implemented** | implemented: `call_dispatcher/repository.py` | — |
| 111 | All events (Pub/Sub → Audit Log Writer) | arrow | **implemented** | implemented: `audit_writer/consumer.py` | — |
| 112 | Call events (Pub/Sub → Call Lifecycle) | arrow | **implemented** | implemented: `call_lifecycle/consumer.py` | — |
| 113 | Tool outcomes / finalized (Pub/Sub → Usage Metering) | arrow | **partial** | implemented: `usage_metering/consumer.py` | — |
| 114 | Usage recorded (Pub/Sub → Billing) | arrow | **missing** | implemented: `billing/consumer.py` | — |
| 115 | Notification requested (Pub/Sub → Notification) | arrow | **implemented** | implemented: `notification_service/consumer.py` (+ `alert.raised`) | — |
| 116 | Event telemetry (Pub/Sub → Observability) | arrow | **missing** | implemented: `event_telemetry/consumer.py` | — |
| 117 | Persist audit entry (Audit → Shared DB commit) | arrow | **implemented** | implemented: `audit_writer/repository.py` | — |
| 118 | Finalize / emit (Lifecycle → Shared DB commit) | arrow | **implemented** | implemented: `call_lifecycle/finalizer.py` | — |
| 119 | Rate / emit (Metering → Shared DB commit) | arrow | **implemented** | implemented: `usage_metering/consumer.py` | — |
| 120 | State + event (Notification/Billing status + follow-up event) | arrow | **partial** | implemented: `notification_service/consumer.py`, `billing/payments/settlement.py` | Arrow source inferred from where the label sits |
| 121 | Usage + event (Billing line items + invoice/payment events) | arrow | **missing** | implemented: `billing/consumer.py`, `billing/invoicing.py` | Same as row 120 |
| 122 | Same PostgreSQL (Shared DB commit → PostgreSQL) | arrow | **implemented** | implemented: `shared/database/connection.py` (one database) | — |
| 123 | Invoice / payment (Billing → Payment provider) | arrow | **missing** | implemented (simplified: fake provider): `billing/payments/fake_provider.py` (`charge(idempotency_key, …)`) | — |
| 124 | Send message (Notification → Email / SMS provider) | arrow | **partial** | implemented (simplified: console/fake SMS): `notification_service/delivery.py`, `senders/`, `sms/` | — |

---

## 2. Code-quality findings (original snapshot)

Line numbers refer to the **pre-change snapshot**. There are 30 findings: 3 critical, 11 high, 12 medium and 4 low.

**Status today:**
- **20 fixed**
- **7 partly fixed**: the main risk is fixed, but a remainder is open
- **0 open**: F9 was fixed by the lead after the first build; F15, F16 and F17 were fixed in the second round (see section 7).

### 2a. Summary with status

| # | Severity | Finding | Status |
|---|---|---|---|
| F1 | critical | Duplicate dial between the provider call and saving `provider_call_id` | **fixed**: `call_dispatcher/repository.py::start_dialing` (`dialing` + `dial_idempotency_key` before dialling), `call_dispatcher/reconciliation.py::reconcile_dials`, `voice_simulator/call_registry.py` (same key → same call), `m006`; `tests/test_simulator_idempotency.py` |
| F2 | critical | No tenant isolation anywhere | **fixed**: `m002`, `api_service/dependencies.py::require_tenant`, `tenant_id` in every repository, `shared/events/outbox.py` (`MissingTenantError`); `tests/test_tenant_isolation.py`; demo checks a cross-tenant 404 |
| F3 | critical | One shared admin key and insecure default secrets | **partly fixed**: per-tenant sha256 keys (`api_service/tenants/`, `m002`), `shared/security/signatures.py`, `shared/security/internal_auth.py`. **Open:** `change-me-*` defaults are still in `shared/config.py:32-33,74,92,96`, and there is no refuse-to-start check outside dev |
| F4 | high | Tenant, customer and config matched by phone or "default" globally | **fixed**: `api_service/webhooks/tenant_resolver.py` (calls row → `tenant_phone_numbers` → reject), customer by `(tenant_id, phone)` in `webhooks/repository.py`; `tests/test_tenant_resolver.py` |
| F5 | high | Correlation trusts `metadata.call_id` and invents calls | **fixed**: `webhooks/tenant_resolver.py::metadata_match_is_trusted`; unknown calls raise `UnknownTenantError` |
| F6 | high | Tool rows stuck in `requested` | **fixed**: `scheduler/jobs/sweep_stuck_tools.py` (→ `failed` + `tool.failed`) |
| F7 | high | Side-effect tools repeat on retry | **fixed**: `tools/create_support_ticket.py` (`support_tickets.tool_invocation_id` UNIQUE, `m004`), `tools/schedule_callback.py` (`build_callback_idempotency_key`), `tools/transfer_to_human.py` |
| F8 | high | Tool side effects committed outside the gateway's transaction | **fixed (mitigated)**: `ToolContext` carries `tenant_id` + `tool_invocation_id` (`tools/base_tool.py`), and every side effect is keyed by it, so a retry after a failed second commit is a no-op. The side effect still commits in its own transaction |
| F9 | high | Event lost when saving the dead letter fails (still ACKed) | **fixed** by the lead: `shared/events/base_consumer.py` no longer ACKs when the dead-letter insert fails; the message stays pending and XAUTOCLAIM retries it |
| F10 | high | Poison outbox rows skipped silently; publish inside DB transaction | **fixed**: `outbox_relay/quarantine.py` + `relay.py` (back-off, quarantine into `dead_letter_events`), `m007` `quarantined_at`, alert `OutboxEventsQuarantined`; `tests/test_outbox_quarantine.py`. Publishing still happens inside the batch transaction, with back-off |
| F11 | high | No real transfer; `transfer-destination-request` ignored | **fixed**: `api_service/transfers/`, `webhooks/live_lookup.py`, `webhooks/call_envelope.py`, `m009` |
| F12 | high | Tool gateway has no authorization | **fixed**: `tools/authorization.py`, `api_service/tool_permissions/`, `m004` `tenant_tool_permissions`; `tests/test_tool_authorization.py` |
| F13 | high | No eligibility (consent, hours, quota) | **fixed**: `call_dispatcher/eligibility.py`, `m006`; `tests/test_dispatch_eligibility.py` |
| F14 | high | PII in logs, events and dead letters | **partly fixed**: console e-mail/SMS senders mask PII (`notification_service/senders/console_sender.py`, `sms/console_sender.py`), audit + inbox masked/redacted. **Open:** `dead_letter_events.envelope` is stored unmasked (`shared/events/base_consumer.py::_dead_letter`) |
| F15 | medium | In-process consumer retry blocks the stream | **fixed**: failed events stay pending and are retried by a back-off reclaim step (`shared/events/retry_policy.py`, `shared/events/base_consumer.py`); new events keep flowing. `tests/test_consumer_retry_policy.py`, `tests/integration/test_redis_consumer_retries.py` |
| F16 | medium | Stream trimming (`maxlen=100_000`) can drop unread events | **fixed**: no MAXLEN on publish; scheduler `trim_event_stream` trims only entries every group read and acked (`shared/events/stream_trim.py`); `event_stream_health` gauges + `ConsumerLagHigh` / `ConsumerPendingStuck` alerts; Redis `noeviction` |
| F17 | medium | No-answer outbound jobs marked completed | **fixed**: `services/workflow_engine/redial_workflows.py` redials no-answer/busy/voicemail outbound calls up to `max_no_answer_redials` with growing delay (migration 013, `tests/test_redial_policy.py`, demo check) |
| F18 | medium | Stuck-job recovery: no cap, no event, wrong home | **partly fixed**: moved to `scheduler` → `call_dispatcher/reconciliation.py::recover_stuck_jobs`, which emits `call_job.failed`. **Open:** no attempt cap on the reset loop |
| F19 | medium | Missed-webhook timeout is blunt and loses late reports | **partly fixed**: configurable `missed_webhook_minutes` + a separate in-progress timeout (`reconciliation.py::reconcile_calls`). **Open:** no provider status poll; a late `call.ended` for a timed-out call is still ignored (`call_lifecycle/consumer.py:113`) |
| F20 | medium | Agent config global, edited in place, not cached | **fixed**: `agent_configs/service.py` (versions + `config.*`), `agent_configs/cache.py`, `m003`; `tests/test_agent_config_cache.py` |
| F21 | medium | Call-job API has no idempotency key | **fixed**: `call_jobs/schemas.py` `idempotency_key` → `shared/scheduling/call_scheduler.py` |
| F22 | medium | No retention controls | **fixed**: `scheduler/jobs/retention_cleanup.py`. Stored objects are not deleted (section 6) |
| F23 | medium | No alert rules, Alertmanager, Grafana or worker health | **fixed**: `infra/prometheus/alert_rules.yml`, `infra/alertmanager/`, `infra/grafana/`, `shared/worker_runner.py` health endpoints, `event_telemetry/` |
| F24 | medium | Notifications sent inside the DB transaction, never retried | **partly fixed**: `notification_service/delivery.py::deliver_with_retries` retries temporary errors. **Open:** the send still runs inside the consumer transaction |
| F25 | medium | Missing interfaces and factories | **fixed**: `shared/commerce/`, `billing/payments/`, `notification_service/sms/`, `shared/storage/`, `shared/task_queue/`, `shared/embeddings/` (each with `base.py` + `factory.py`) |
| F26 | medium | Global rate card; thin `usage.recorded` | **fixed**: `usage_metering/rate_card.py`, `m008` `rate_cards`; `tests/test_rate_card.py` |
| F27 | low | Webhook handler and tools mix responsibilities | **fixed**: `webhooks/` split into `classifier.py`, `tenant_resolver.py`, `call_envelope.py`, `tool_envelope.py` and `live_lookup.py`; tools no longer run raw SQL |
| F28 | low | Normalizer edge cases | **partly fixed**: the gateway import is gone (`webhooks/tool_envelope.py`). **Open:** non-inbound call types still map to `outbound` (`webhooks/normalizer.py:67`), and the dedupe key still embeds a raw timestamp (`:86`) |
| F29 | low | Too clever / leaky code | **partly fixed**: `choose_scenario` moved to `call_dispatcher/scenarios.py` with tests, and redaction has tests (`tests/test_redaction.py`). **Open:** the tool list is still kept in both `tools/registry.py` and `assistant_builder.py::TOOL_DEFINITIONS` |
| F30 | low | Knowledge search: unescaped wildcard, no tenant | **fixed**: `knowledge/repository.py` (tenant-filtered pgvector search), `m004` |

### 2b. Details (original code)

#### Critical

**F1. Duplicate dial between the provider call and saving `provider_call_id` (critical).**
- **Where:** `services/call_dispatcher/dispatcher.py:124-135`, `:128-132`; `recovery.py:46-56`; `voice_providers/simulator_provider.py:21-31`; `vapi_provider.py:23-34`; `services/voice_simulator/routes.py:38-54`.
- **How it fails:**
  - The provider accepts the call, then the dispatcher crashes before `handle_dial_success`. The job stays `claimed`, and after 5 minutes recovery resets it to `pending`, so the customer is called again.
  - Or the HTTP request times out after the provider already created the call, and `handle_dial_failure` reschedules it.
  - No idempotency key is sent, and the simulator creates a new call on every POST.
- **Fix:** Save a `dialing` state with a key before dialling. Send the key to the provider. Reconcile by key instead of redialling.

**F2. No tenant isolation anywhere (critical).**
- **Where:** `shared/events/domain_event.py:27-40`; `services/api_service/customers/repository.py:21-26`, `calls/repository.py:10-51`, `admin/repository.py:8-43`; `db/migrations/001_initial_schema.sql:15`.
- **How it fails:** With a second business onboarded, anyone holding the key reads and changes everyone's customers, calls, transcripts and usage. The same phone number cannot exist in two tenants.
- **Fix:** `tenant_id` everywhere, `require_tenant`, tenant filters in every query, and an isolation test.

**F3. One shared admin key and insecure default secrets (critical).**
- **Where:** `services/api_service/dependencies.py:42-46`; `shared/config.py:32-33`; `.env:6,8`; `shared/voice/assistant_builder.py:81,114`.
- **How it fails:**
  - A deployment that forgets to set the env vars starts with publicly known keys and gives full access.
  - One Vapi webhook secret is copied into every tool definition and shared by all tenants.
- **Fix:** Per-tenant hashed keys, HMAC for commerce/payment webhooks, an internal token, and refusing to start with defaults.

#### High

**F4. Tenant, customer and config matched by phone or "default" globally (high).**
- **Where:** `services/api_service/webhooks/repository.py:26-27`; `call_resolver.py:47-54`; `handlers.py:84-93`; `services/call_dispatcher/job_repository.py:52-62`.
- **How it fails:** A caller to business B gets business A's prompt, and `get_customer_profile` reads A's data out loud.
- **Fix:** Resolve the tenant from the dialled number or our own calls row. Match the customer by `(tenant_id, phone)`.

**F5. Webhook correlation trusts `metadata.call_id` and invents calls (high).**
- **Where:** `services/api_service/webhooks/call_resolver.py:36-44`; `webhooks/repository.py:17-23`.
- **How it fails:**
  - A webhook for provider call X that carries call Y's `metadata.call_id` is attached to Y, even when Y already has another provider id.
  - Unknown webhooks create orphan call rows.
- **Fix:** Accept the metadata match only when the provider id is NULL or equal. Reject unknown calls.

**F6. Tool rows stuck in `requested` (high).**
- **Where:** `services/api_service/tools/gateway.py:71-94`, `:104-105`; `webhooks/handlers.py:154-163`.
- **How it fails:** A crash between `_save_requested` and `_save_succeeded` means every Vapi retry hears "still being processed". The row never finishes, and no `tool.failed` is emitted.
- **Fix:** A sweep job marks old `requested` rows failed and emits `tool.failed`.

**F7. Side-effect tools repeat on retry (high).**
- **Where:** `services/api_service/tools/create_support_ticket.py:20-27`; `schedule_callback.py:28-37`; `transfer_to_human.py:25-26`; timeout at `gateway.py:129`.
- **How it fails:** The ticket commits, then the tool times out and is recorded as failed. The LLM retries and a second ticket is created. A callback scheduled twice means the customer is phoned twice.
- **Fix:** Key every side effect by `tool_invocation_id`.

**F8. Tool side effects committed outside the gateway transaction (high).**
- **Where:** `services/api_service/tools/transfer_to_human.py:13-26`; `create_support_ticket.py:20-27`; `gateway.py:166-184`.
- **How it fails:**
  - The side effect commits, then the `tool.succeeded` commit fails. Support gets a hand-off for a tool that is recorded as failed.
  - The transfer event has no `tool_invocation_id`.
- **Fix:** Pass `tool_invocation_id` in the context and make side effects idempotent by it.

**F9. Events lost when dead-lettering fails (high).**
- **Where:** `shared/events/base_consumer.py:115-128`, `:169-184`.
- **How it fails:** Postgres is down, so the handler fails 3 times and the dead-letter INSERT also fails. The message is still ACKed, so it never reaches `dead_letter_events` and cannot be replayed.
- **Fix:** Do not ACK when the dead letter could not be saved.

**F10. Poison outbox rows skipped silently; publishing inside the DB transaction (high).**
- **Where:** `services/outbox_relay/relay.py:69-84`, `:75`, `:121-125`.
- **How it fails:**
  - A row that fails 10 times is ignored forever, with no alert and no DLQ.
  - Up to 100 Redis round-trips run while row locks are held.
- **Fix:** Quarantine with a DLQ copy and an alert, plus back-off.

**F11. No real transfer (high).**
- **Where:** `services/api_service/tools/transfer_to_human.py:1-31`; `handlers.py:51-53`, `:81`, `:123`.
- **How it fails:** The caller asks for a human and nothing transfers. A Vapi `transfer-destination-request` gets `{"ok": true}` with no destination.
- **Fix:** Approved destinations, a synchronous destination answer, and `call.transferred`.

**F12. The tool gateway has no authorization (high).**
- **Where:** `services/api_service/tools/gateway.py:114-127`; `shared/voice/assistant_builder.py:71-84`.
- **How it fails:** `enabled_tools` only controls which tools are advertised. A forged or prompt-injected call can run any registered tool.
- **Fix:** Check tenant permissions and the agent config before execution.

**F13. No eligibility checks (high).**
- **Where:** `services/call_dispatcher/job_repository.py:21-50`.
- **How it fails:** Customers who opted out get dialled, calls are placed at 3 a.m. local time, and tenants over quota keep dialling.
- **Fix:** Eligibility after the claim, emitting `call_job.blocked` or `call_job.deferred`.

**F14. PII in logs, events and dead letters (high).**
- **Where:** `services/notification_service/senders/console_sender.py:19-23`; `services/api_service/tools/gateway.py:158-162`, `:169-173`; `shared/events/base_consumer.py:180`; `services/api_service/webhooks/inbox.py:25`.
- **How it fails:** Phone numbers, e-mails and transcripts end up in logs and in tables engineers can read, with no retention.
- **Fix:** Mask PII in logs and dead letters, and apply retention.

#### Medium

**F15. In-process retry blocks the stream (medium).**
- **Where:** `shared/events/base_consumer.py:103-125`.
- **How it fails:** One failing event stalls the consumer. A database outage longer than about 7 s sends healthy events to the DLQ.
- **Fix:** Redeliver with a delivery-count limit instead of sleeping.

**F16. Stream trimming can drop unread events (medium).**
- **Where:** `shared/events/event_bus.py:71-76`.
- **How it fails:** A consumer group that is down while more than 100k events are published loses the unread ones without an error.
- **Fix:** A larger cap plus a consumer-lag alert.

**F17. No-answer jobs marked completed (medium).**
- **Where:** `services/call_lifecycle/finalizer.py:51-52` via `consumer.py:105`.
- **How it fails:** `customer-did-not-answer` gives a `failed` outcome, yet the job is still `completed`, so it is never retried.
- **Fix:** Complete the job only for a `completed` or `transferred` outcome.

**F18. Stuck-job recovery has no cap, no event, and the wrong home (medium).**
- **Where:** `services/call_dispatcher/recovery.py:46-59`; `dispatcher.py:75`.
- **How it fails:** A job that crashes the dispatcher every time loops forever, with no audit trail. Every replica runs its own timer.
- **Fix:** A scheduler job with an event and an attempt cap.

**F19. Missed-webhook timeout is blunt and loses late reports (medium).**
- **Where:** `services/call_dispatcher/recovery.py:26`, `:61-95`; `services/call_lifecycle/consumer.py:82-84`.
- **How it fails:** A call longer than 60 minutes is marked `failed`. Its later end-of-call report is ignored, and the transcript and billing are lost.
- **Fix:** A configurable timeout, a provider status check, and accepting a late `call.ended`.

**F20. Agent config is global, edited in place and not cached (medium).**
- **Where:** `services/api_service/agent_configs/routes.py:34-50`; `repository.py:12-14`, `:52-55`; `webhooks/handlers.py:84-87`.
- **How it fails:**
  - An edit changes calls already in progress.
  - There are no versions or events.
  - Every `assistant-request` hits the DB.
- **Fix:** Versions, `config.*` events and a TTL cache.

**F21. The call-job API has no idempotency key (medium).**
- **Where:** `services/api_service/call_jobs/routes.py:17-38`; `call_jobs/service.py:17-46`.
- **How it fails:** A client retry creates two jobs, so the customer gets two calls.
- **Fix:** `schedule_call_job` is idempotent by `idempotency_key`.

**F22. No retention controls (medium).**
- **Where:** `services/outbox_relay/cleanup.py:35-44` is the only cleanup.
- **How it fails:** Audit, inbox, processed-event and dead-letter rows, with PII, are kept forever.
- **Fix:** A retention job driven by `tenants.retention_days`.

**F23. No alerting, dashboards or worker health (medium).**
- **Where:** `infra/prometheus/prometheus.yml:1-19`; `shared/worker_runner.py:41-64`.
- **How it fails:** Outbox backlog, DLQ growth or a dead consumer pages nobody.
- **Fix:** Alert rules, Alertmanager, Grafana and health endpoints.

**F24. Notifications sent inside the DB transaction and never retried (medium).**
- **Where:** `services/notification_service/consumer.py:45-59`; `senders/smtp_sender.py:16`.
- **How it fails:** A slow SMTP server blocks pooled connections. A temporary 4xx error is recorded as failed forever.
- **Fix:** Bounded retry with back-off and a short send timeout.

**F25. Missing interfaces and factories (medium).**
- **Where:** `services/notification_service/senders/factory.py:21-35`. Commerce, payment, storage, task queue and embeddings have no code.
- **How it fails:** Swapping a provider means editing business code.
- **Fix:** A `base.py` + `factory.py` for each swappable system.

**F26. Global rate card, thin `usage.recorded` (medium).**
- **Where:** `services/usage_metering/pricing.py:37-43`; `consumer.py:64-72`.
- **How it fails:** There are no per-tenant prices, and billing cannot dedupe or explain a line item.
- **Fix:** A `rate_cards` table and the full payload.

#### Low

**F27. The webhook handler and tools mix responsibilities (low).**
- **Where:** `services/api_service/webhooks/handlers.py:36-164`; `tools/create_support_ticket.py:20-27`; `get_call_history.py:25-36`.

**F28. Normalizer edge cases (low).**
- **Where:** `services/api_service/webhooks/normalizer.py:12`, `:32`, `:46-49`.
- **How it fails:** A web call becomes "outbound", and a message without a timestamp gets a `…:None` dedupe key, so later messages are dropped as duplicates.

**F29. Too clever / leaky code (low).**
- **Where:** `services/call_dispatcher/dispatcher.py:44-51` (simulator scenario chosen from free text); `shared/security/redaction.py:13-15`; `tools/registry.py:17-24` together with `assistant_builder.py:15-66`.

**F30. Knowledge search (low).**
- **Where:** `services/api_service/knowledge/repository.py:36-47`.
- **How it fails:** The `%` wildcard is not escaped, and the search has no tenant scope.

**Things the original code does well, kept as they are:**
- The transactional outbox and the idempotent consumer transaction.
- Audit is a true terminal consumer.
- Usage is unique by `source_key`.
- The finalizer locks the call row (`FOR UPDATE`).
- Secrets are compared in constant time and fail closed.
- The containers run as a non-root user.

---

## 3. Gap plan (build order, as executed)

| Step | What | Scope | Migration | Fixes |
|---|---|---|---|---|
| 1 | Foundation: tenants, `tenant_id` everywhere, envelope v2, `MissingTenantError`, event names, settings, worker health, internal token, `schedule_call_job(CallJobRequest)`, pgvector image | foundation | `m002` | F2, F21, F23 (health) |
| 2 | API tenancy + config: `require_tenant`, tenants admin, versioned configs + cache + `config.*`, campaigns, dashboard | api tenancy | `m003` | F2, F3 (partly), F20 |
| 3 | Ingress: classifier, envelopes, tenant resolver, safe correlation, commerce/payment/Alertmanager webhooks, transfers | ingress | `m009` | F4, F5, F11, F27, F28 (partly) |
| 4 | Tool gateway / RAG: authorization, side-effect idempotency, embeddings, pgvector search, commerce tools | tool gateway | `m004` | F7, F8, F12, F30 |
| 5 | Commerce: `CommerceProvider` + mock service | commerce | none (005 unused) | F25 |
| 6 | Dispatcher + task queue: `TaskQueue`, eligibility, `dialing` + key, simulator dedupe, reconciliation endpoints | dispatcher | `m006` | F1, F13, F18 (partly), F19 (partly) |
| 7 | Workflow, scheduler, reliability: workflow engine, 9 scheduler jobs, outbox quarantine | workflow + scheduler | `m007` | F6, F10, F22 |
| 8 | Billing / payments: billing consumer, rate cards, invoices, fake payment provider | billing | `m008` | F25, F26 |
| 9 | Storage, artifacts, notifications: `StorageProvider`, transcript artifacts, SMS, alert notifications, retries, PII-safe logs | storage + notifications | `m011` | F14 (partly), F24 (partly), F25 |
| 10 | Observability: alert rules, Alertmanager, Grafana, event-telemetry | observability | none (010 unused) | F23 |
| 11 | Demo, docs, integration | lead | — | DoD |

---

## 4. Intentional simplifications

Everything runs locally with **no paid accounts**. Each stand-in sits behind an interface with a `create_*` factory.

| Diagram product | Local stand-in | Interface / factory | Notes |
|---|---|---|---|
| Cloud Pub/Sub | **Redis Streams** + consumer groups + DLQ stream | `shared/events/event_bus.py::EventBus` | A Pub/Sub adapter (`shared/events/pubsub_event_bus.py`) is written but has not been run against GCP |
| Cloud Tasks | **Redis sorted set** + `task-queue` HTTP delivery with retries | `shared/task_queue/base.py::TaskQueue` | Idempotent task ids; `requeue_overdue_jobs` is the safety net |
| Cloud Scheduler | `scheduler` service (asyncio timers + `POST /jobs/{name}/run`) | — | Runs recorded in `scheduled_job_runs` |
| Cloud Storage | **SeaweedFS** S3 API (compose service `object-storage`, image `chrislusf/seaweedfs:3.80`, credentials `infra/object-storage/s3.json`). The planned MinIO image could not be pulled on this machine | `shared/storage/base.py::StorageProvider`; `shared/storage/minio_provider.py` is a generic S3 client used against SeaweedFS (`STORAGE_PROVIDER=minio`, `MINIO_ENDPOINT=object-storage:8333`) | The DB stores only keys. Local filesystem and GCS (`gcs_provider.py`, not run) are also available |
| Embedding model | **Hashing embeddings** (256 dims, deterministic) | `shared/embeddings/base.py::EmbeddingProvider` | Lexical, not semantic. An OpenAI adapter is written but not run |
| Commerce / CRM | `commerce-mock` service (fake store + signed webhooks) | `shared/commerce/base.py::CommerceProvider` | — |
| Payment provider (TBD) | `FakePaymentProvider` | `services/billing/payments/base.py::PaymentProvider` | The diagram leaves the provider undecided |
| SMS provider (TBD) | Console / fake SMS sender | `services/notification_service/sms/base.py::SmsSender` | E-mail can use real SMTP |
| Vapi + PSTN | `voice-simulator` (fake Vapi) | `VoiceProvider` (`simulator` / `vapi`) | Real Vapi is selectable |
| Rate card / SLOs (TBD) | Demo prices in `rate_cards`; draft alert thresholds | — | Configuration, not code |
| Tenant auth | Per-tenant API key (sha256 stored) | `api_service/dependencies.py::require_tenant` | No JWT, users or roles |

---

## 5. Verification

These results are from the integration run after all workstreams finished:

| Check | Result |
|---|---|
| `docker compose up -d --build` | **21 containers**; all app services healthy; migrations **001–011 applied** |
| `.venv/bin/python scripts/demo_call.py` | **Passed twice**. Each run places 10 calls across acme + globex, covering: <br>• outbound calls <br>• an inbound call on each tenant line <br>• a transfer forwarded to `+15559990001` <br>• a campaign launched for 2 customers <br>• commerce `order.delayed` → a call that uses the `lookup_order` tool <br>• a tenant-isolation check (404 across tenants) <br>• an invoice finalized and paid via scheduler → billing → fake payment provider |
| `.venv/bin/python -m pytest tests -q` | **283 passed** |
| Prometheus | **14/14 targets up**, **10 alert rules loaded**, none firing |
| Jaeger | One trace of the commerce-triggered call spans **13 services**. The 14th, scheduler, runs on cron and is not part of the call trace |
| Object storage | **20 transcript artifacts** stored |
| Dead letters | **0** |
| Scheduler | All **9 jobs** succeeding |
| Logs | **Zero ERROR / Traceback lines** in app service logs. The only error-looking lines are Grafana's upstream "xychart already registered" startup message and SeaweedFS INFO-level boot retries |

---

## 6. Known remaining limitations

- **Missed-webhook reconciliation is timeout only.** `reconcile_calls` does not ask the provider for the call status (F19). A late end-of-call report for a timed-out call is ignored.
- **Cloud adapters run against emulators, not real cloud accounts.** Pub/Sub (official emulator), GCS (fake-gcs-server) and Stripe (stripe-mock) are exercised by integration tests; the OpenAI adapter runs in the stack against our OpenAI-compatible embedding-service. Pointing them at real accounts only needs credentials.
- **Embedding model is small.** all-MiniLM-L6-v2 (384 dims) runs locally; swap to a hosted model by changing `OPENAI_BASE_URL` / `EMBEDDING_MODEL`.
- **Twilio has no official mock**, so `sms-gateway-mock` is our own Twilio-compatible endpoint; Stripe runs against the official stripe-mock with a fixture that makes PaymentIntents succeed.
- **Retention deletes `call_artifacts` rows but not the stored objects** in object storage.
- **`tool_invocations.provider_tool_call_id` is unique globally**, not per tenant.
- **No SSO/OIDC or password reset flow.** Users log in with email + password (scrypt) and get an HS256 JWT; roles owner/admin/viewer.
- **The dashboard is minimal**: one static page over the REST API.
- **Open review findings:**
  - The remainders of the partly fixed findings:
    - F3: default secrets are still in config.
    - F14: dead-letter envelopes are unmasked.
    - F18: the stuck-job reset loop has no attempt cap.
    - F24: notifications are still sent inside the consumer transaction.
    - F28: normalizer edge cases remain.
    - F29: the tool list is still kept in two places.


## 7. Second round: closing the remaining gaps

| Gap | What was built | Verified by |
|---|---|---|
| Consumer retries blocked the stream (F15) | Non-blocking retries: pending + back-off reclaim, dead-letter after max deliveries | unit + Redis integration test |
| Redis trimming could drop unread events, no lag alert (F16) | Safe `XTRIM MINID`, lag/pending/length gauges, 2 alert rules, 2 Grafana panels, Redis `noeviction` | unit tests, live scheduler job, promtool |
| No-answer calls never redialled (F17) | Workflow redial policy, migration 013 | demo check: 2 redials per no-answer job |
| Pub/Sub, GCS, OpenAI adapters never run | Pub/Sub + GCS integration tests on emulators (`--profile emulators`); OpenAI adapter used by the stack against `embedding-service` | `tests/integration/*` (all pass) |
| Word-matching embeddings | `embedding-service` (OpenAI wire format, all-MiniLM-L6-v2 via fastembed, baked into the image), migration 012 (vector(384) + model column, auto re-embed) | "can I get my money back" -> Refund policy |
| Fake payment / SMS | `StripePaymentProvider` (stripe-mock), `TwilioSmsSender` (sms-gateway-mock), SMTP to Mailpit | payments `pi_...` succeeded; e-mails in Mailpit |
| Recordings kept as URL | Allow-listed, size-capped download into object storage (kind `recording`) | demo check: 24,044-byte audio/wav artifact |
| API keys only | Users (scrypt), JWT login, roles owner/admin/viewer, `require_writer`, dashboard login, migration 014 | `tests/test_user_login.py` (viewer 403 on writes, cross-tenant 404) |

Final verification (fresh `docker compose --profile emulators down -v` + `up -d --build`): 27 containers, every
healthchecked one healthy, migrations 001-014 applied; demo passed twice; pytest 432 passed (incl. emulator
integration tests); Prometheus 16/16 targets up, 12 alert rules, none firing; one Jaeger trace spans 13 services;
24 transcript + 18 recording artifacts; 4 Stripe payments succeeded; 0 dead letters; zero ERROR lines in logs.
