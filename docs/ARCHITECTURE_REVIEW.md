# Architecture review: Voice Agent vs. "AI Commerce Agent Platform — Event-driven HLD"

This review compares the **original code** (the one-hour first version, before the completion work) with the
architecture diagram `Untitled-2026-09-14-2344.excalidraw.svg`. It then records where the **completed code** implements
each part. The integration contract is `docs/CONTRACTS.md`.

The document has nine parts:

1. **Traceability matrix.** Every label in the diagram: the original state, and the files that implement it now.
2. **Code-quality findings** in the original code, with `file:line`, severity, failure scenario, fix and current status.
3. **Gap plan.** The order the work was built in.
4. **Intentional simplifications.** Local stand-ins for Google Cloud products and "Provider TBD" items.
5. **Verification.** What was run and what it showed.
6. **Known remaining limitations.**
7. **Second round** (closing the remaining gaps).
8. **Call workflow traceability** against the owner's call flow (live call, call end, after the call), with a sequence diagram and the remaining gaps.
9. **Structure audit** (SOLID / factory / beginner-readability) of `services/` and `shared/`.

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
| 17 | transfer / report | ellipse | **partial**: `call.transfer_requested` only | implemented: `api_service/transfers/service.py`, `webhooks/call_envelope.py` (`forwarding` → `call.transferred`; end-of-call-report → `call_reports` row + `call.report.received`, `m015`), `call_lifecycle/consumer.py` | — |
| 18 | commerce.* | ellipse | **missing** | implemented: `api_service/commerce_webhooks/` (`routes.py`, `normalizer.py`, `service.py`) | — |
| 19 | payment.* / config.* | ellipse | **missing** | implemented: `billing/payments/settlement.py`, `api_service/payments/`, `api_service/agent_configs/service.py` | — |
| 20 | Cloud Storage — Knowledge / call artifacts | box | **missing**: only `calls.recording_url` | implemented (simplified: SeaweedFS S3 instead of GCS): `shared/storage/` (`base.py`, `local_provider.py`, `minio_provider.py` = generic S3 client, `gcs_provider.py`, `factory.py`), compose `object-storage` (`chrislusf/seaweedfs:3.80`, `infra/object-storage/s3.json`), `m011` (`call_artifacts`) | Keys start with `tenants/<tenant_id>/` |
| 21 | Webhook / Event Normalizer — Verify, map tenant, correlate; Deduplicate / redact | box | **partial**: map tenant missing | implemented: `api_service/webhooks/` (`normalizer.py`, `tenant_resolver.py`, `call_resolver.py`, `call_envelope.py`, `tool_envelope.py`, `inbox.py`), `shared/security/signatures.py` | `tests/test_tenant_resolver.py`, `tests/test_signatures.py` |
| 22 | PostgreSQL + pgvector — Raw event inbox / outbox; Audit, calls, usage, billing | box | **partial**: no pgvector, billing or tenant | implemented: `pgvector/pgvector:pg16` (`docker-compose.yml`), `m002`–`m011` (`CREATE EXTENSION vector` in `m004`) | — |
| 23 | Event Processing — Outbox relay / workflow handlers; Retries / reconciliation | box | **partial**: outbox relay only | implemented: `outbox_relay/` (`relay.py`, `quarantine.py`), `workflow_engine/` (`commerce_workflows.py`, `campaign_workflows.py`, `billing_workflows.py`), `call_dispatcher/reconciliation.py`, `m007` | — |
| 24 | Cloud Pub/Sub — Domain events / subscriptions; Dead-letter routing | box | **implemented** (Redis Streams) | implemented (simplified: Redis Streams): `shared/events/event_bus.py`, `shared/events/base_consumer.py`; Pub/Sub adapter `shared/events/pubsub_event_bus.py` (not run) | — |
| 25 | Audit Log Writer — All accepted domain events | box | **implemented**, no tenant/retention | implemented: `audit_writer/`, `scheduler/jobs/retention_cleanup.py` | `tests/test_audit_terminal.py` |
| 26 | Call Lifecycle Manager — State / finalization | box | **implemented** | implemented: `call_lifecycle/` (`consumer.py`, `finalizer.py`, `outcome.py`); everything after `call.finalized` (artifacts, summary, intent/resolution, CRM, notifications, callback) lives in `post_call_processor/` | Moved on branch `feat/workflow-alignment`, see section 8 |
| 27 | Usage Metering — Voice + tool usage ledger | box | **implemented**, global rate card | implemented: `usage_metering/` (`consumer.py`, `rate_card.py`, `pricing.py`), `m008` (`rate_cards`, `usage_records.rate_card_id/currency/unit`) | — |
| 28 | Billing — Rated usage / invoices | box | **missing** | implemented: `billing/` (`consumer.py`, `invoicing.py`, `periods.py`, `invoice_totals.py`, `routes.py`), `api_service/billing/`, `m008` (`invoices`, `billing_line_items`, `payments`) | — |
| 29 | Notification Module — Summaries / alerts | box | **partial**: e-mail only, SMS printed | implemented: `notification_service/` (`consumer.py`, `channel_router.py`, `delivery.py`, `alerts/templates.py`), `m011` (`notifications.template`, `source_event_type`) | — |
| 30 | Observability — Logs / traces / alerts | box | **partial**: no alerts, Alertmanager or Grafana | implemented: `infra/prometheus/alert_rules.yml`, `infra/alertmanager/alertmanager.yml`, `infra/grafana/` (provisioning + `dashboards/voice_agent_overview.json`), `event_telemetry/`, `api_service/alerts/` | No tables needed (no 010) |
| 31 | Shared DB commit — Idempotent consumer transaction; State + outbox | box | **implemented**: `base_consumer.py:143-158`, `outbox.py` | implemented: `shared/events/base_consumer.py`, `shared/events/outbox.py` (`MissingTenantError`) | — |
| 32 | call.finalized | ellipse | **implemented** | implemented: `call_lifecycle/finalizer.py` | — |
| 33 | notification.requested | ellipse | **implemented** | implemented: `post_call_processor/notifications.py`, `workflow_engine/billing_workflows.py`, `workflow_engine/commerce_workflows.py` | The lifecycle no longer emits it (see row 53) |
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
| 41 | Lane 03 / Event subscribers — independent consumer transactions | note | **partial** | implemented: 9 consumer groups (audit, event-telemetry, lifecycle, post-call-processor, metering, billing, notification, workflow-engine, task-queue) | — |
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
| 53 | Lifecycle emits call.finalized / notification.requested | note | **implemented** | implemented (moved): `call_lifecycle/finalizer.py` emits `call.finalized`; `notification.requested` is emitted one step later by `post_call_processor/notifications.py` (consumer of `call.finalized`) | Deliberate deviation from the diagram: the lifecycle only finalizes |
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
| 84 | Artifact upload/download is performed by application code | note | **missing** | implemented: `post_call_processor/artifacts/archiver.py` (+ `recording_downloader.py`), `api_service/knowledge/service.py`, `api_service/artifacts/` | — |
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

Sections 1, 2b, 3, 5 and 7 retain the historical build evidence; section 8 and the status tables describe the revamp. Original finding line numbers refer to the **pre-change snapshot**. There are 30 findings: 3 critical, 11 high, 12 medium and 4 low.

**Status today:**
- **30 fixed** (including F8, mitigated by idempotent side effects)
- **0 partly fixed**
- **0 open** in the original findings table; residual limits are tracked in section 6.

### 2a. Summary with status

| # | Severity | Finding | Status |
|---|---|---|---|
| F1 | critical | Duplicate dial between the provider call and saving `provider_call_id` | **fixed**: `call_dispatcher/repository.py::start_dialing` (`dialing` + `dial_idempotency_key` before dialling), `call_dispatcher/reconciliation.py::reconcile_dials`, `voice_simulator/call_registry.py` (same key → same call), `m006`; `tests/test_simulator_idempotency.py` |
| F2 | critical | No tenant isolation anywhere | **fixed**: `m002`, `api_service/dependencies.py::require_tenant`, `tenant_id` in every repository, `shared/events/outbox.py` (`MissingTenantError`); `tests/test_tenant_isolation.py`; demo checks a cross-tenant 404 |
| F3 | critical | One shared admin key and insecure default secrets | **fixed**: T02: shared/security/secret_guard.py refuses change-me strings outside local/test before API and worker startup; tenant hashed keys remain. See §6 for the local-twin exceptions. |
| F4 | high | Tenant, customer and config matched by phone or "default" globally | **fixed**: `api_service/webhooks/tenant_resolver.py` (calls row → `tenant_phone_numbers` → reject), customer by `(tenant_id, phone)` in `webhooks/repository.py`; `tests/test_tenant_resolver.py` |
| F5 | high | Correlation trusts `metadata.call_id` and invents calls | **fixed**: `webhooks/tenant_resolver.py::metadata_match_is_trusted`; unknown calls raise `UnknownTenantError` |
| F6 | high | Tool rows stuck in `requested` | **fixed**: `scheduler/jobs/sweep_stuck_tools.py` (→ `failed` + `tool.failed`) |
| F7 | high | Side-effect tools repeat on retry | **fixed**: `tools/create_support_ticket.py` (`support_tickets.tool_invocation_id` UNIQUE, `m004`), `tools/schedule_callback.py` (`build_callback_idempotency_key`), `tools/transfer_to_human.py` |
| F8 | high | Tool side effects committed outside the gateway's transaction | **fixed** (mitigated): `ToolContext` carries `tenant_id` + `tool_invocation_id` (`tools/base_tool.py`), and every side effect is keyed by it, so a retry after a failed second commit is a no-op. The side effect still commits in its own transaction |
| F9 | high | Event lost when saving the dead letter fails (still ACKed) | **fixed** by the lead: `shared/events/base_consumer.py` no longer ACKs when the dead-letter insert fails; the message stays pending and XAUTOCLAIM retries it |
| F10 | high | Poison outbox rows skipped silently; publish inside DB transaction | **fixed**: `outbox_relay/quarantine.py` + `relay.py` (back-off, quarantine into `dead_letter_events`), `m007` `quarantined_at`, alert `OutboxEventsQuarantined`; `tests/test_outbox_quarantine.py`. Publishing still happens inside the batch transaction, with back-off |
| F11 | high | No real transfer; `transfer-destination-request` ignored | **fixed**: `api_service/transfers/`, `webhooks/live_lookup.py`, `webhooks/call_envelope.py`, `m009` |
| F12 | high | Tool gateway has no authorization | **fixed**: `tools/authorization.py`, `api_service/tool_permissions/`, `m004` `tenant_tool_permissions`; `tests/test_tool_authorization.py` |
| F13 | high | No eligibility (consent, hours, quota) | **fixed**: `call_dispatcher/eligibility.py`, `m006`; `tests/test_dispatch_eligibility.py` |
| F14 | high | PII in logs, events and dead letters | **fixed**: T04: consumer and relay mask dead-letter envelopes while preserving envelope headers and UUID identity; existing audit/inbox masking remains. Raw errors and masked replay limits are in §6. |
| F15 | medium | In-process consumer retry blocks the stream | **fixed**: failed events stay pending and are retried by a back-off reclaim step (`shared/events/retry_policy.py`, `shared/events/base_consumer.py`); new events keep flowing. `tests/test_consumer_retry_policy.py`, `tests/integration/test_redis_consumer_retries.py` |
| F16 | medium | Stream trimming (`maxlen=100_000`) can drop unread events | **fixed**: no MAXLEN on publish; scheduler `trim_event_stream` trims only entries every group read and acked (`shared/events/stream_trim.py`); `event_stream_health` gauges + `ConsumerLagHigh` / `ConsumerPendingStuck` alerts; Redis `noeviction` |
| F17 | medium | No-answer outbound jobs marked completed | **fixed**: `services/workflow_engine/redial_workflows.py` redials no-answer/busy/voicemail outbound calls up to `max_no_answer_redials` with growing delay (migration 013, `tests/test_redial_policy.py`, demo check) |
| F18 | medium | Stuck-job recovery: no cap, no event, wrong home | **fixed**: T16: recovery_resets is capped by max_stuck_job_resets; recovery gives up with call_job.failed and fails only undialed queued/ringing calls. |
| F19 | medium | Missed-webhook timeout is blunt and loses late reports | **fixed**: T05/T10/T15: provider status poll precedes timeout decisions; ended facts finalize missing reports; late reports enrich without rebilling. Late call.ended alone still obeys forward-only status. |
| F20 | medium | Agent config global, edited in place, not cached | **fixed**: `agent_configs/service.py` (versions + `config.*`), `agent_configs/cache.py`, `m003`; `tests/test_agent_config_cache.py` |
| F21 | medium | Call-job API has no idempotency key | **fixed**: `call_jobs/schemas.py` `idempotency_key` → `shared/scheduling/call_scheduler.py` |
| F22 | medium | No retention controls | **fixed**: T13: retention deletes the stored object before removing its call_artifacts row; missing objects are safe and failed deletes keep the row for retry. |
| F23 | medium | No alert rules, Alertmanager, Grafana or worker health | **fixed**: `infra/prometheus/alert_rules.yml`, `infra/alertmanager/`, `infra/grafana/`, `shared/worker_runner.py` health endpoints, `event_telemetry/` |
| F24 | medium | Notifications sent inside the DB transaction, never retried | **fixed**: T09: two-phase delivery sends outside the DB transaction with retries; stuck sending becomes unknown and is never resent automatically. |
| F25 | medium | Missing interfaces and factories | **fixed**: `shared/commerce/`, `billing/payments/`, `notification_service/sms/`, `shared/storage/`, `shared/task_queue/`, `shared/embeddings/` (each with `base.py` + `factory.py`) |
| F26 | medium | Global rate card; thin `usage.recorded` | **fixed**: `usage_metering/rate_card.py`, `m008` `rate_cards`; `tests/test_rate_card.py` |
| F27 | low | Webhook handler and tools mix responsibilities | **fixed**: `webhooks/` split into `classifier.py`, `tenant_resolver.py`, `call_envelope.py`, `tool_envelope.py` and `live_lookup.py`; tools no longer run raw SQL |
| F28 | low | Normalizer edge cases | **fixed**: T03: only outboundPhoneCall creates an outbound call; timestamp-free semantic dedupe keys and tenant-scoped tool ids prevent cross-tenant collisions. |
| F29 | low | Too clever / leaky code | **fixed**: scenario choice lives in one place (`voice_simulator/scenarios/factory.py::scenario_for_reason`), redaction has behavior tests, and `shared/voice/tool_catalog.py` plus registry parity validation prevent advertised tool contracts drifting from implementations |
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

These limits remain after T01–T17; a fixed workflow row is not a production reliability guarantee.

- **L1.** The config_cache_seconds stale-cache window remains when the first tenant default changes. A stored NULL config id answers through the default chain, which can disagree briefly with authorization.
- **L2.** The secret guard covers API and run_worker processes outside local/test. Local twins (voice_simulator, commerce_mock, sms_gateway_mock, embedding_service) and migrate bypass it; non-change-me development credentials are not rejected.
- **L3.** Dead-letter replay republishes masked payloads; PII-dependent consumers cannot recover the original values from that replay. Raw outbox preference is a follow-up.
- **L4.** CARD_PATTERN can corrupt UUID-like strings in audit payloads. The dead-letter masker preserves envelope headers and UUIDs, but the audit masker is unchanged.
- **L5.** dead_letter_events.error_message remains raw; exceptions can still contain sensitive data even though the envelope is masked.
- **L6.** A dispatcher-failed call with a late report stays billed at zero. Existing billed duration never changes; late_report_duration_drift_seconds measures reported-versus-billed drift.
- **L7.** A dead-lettered call.report.missing leaves report_missing_at set and requires manual replay; reconciliation does not emit a fresh marker automatically.
- **L8.** Automatic httpx client spans can include ?phone= query parameters for commerce and CRM reads. Explicit application logs are redacted, but the tracing hook still needs filtering.
- **L9.** The Anthropic adapter has not been exercised against the real API. Local fake responses and adapter HTTP tests do not measure real account/model compatibility.
- **L10.** The SMTP worker thread keeps running after an asyncio timeout. A message recorded failed can still arrive, or be delivered twice following an explicit retry.
- **L11.** Expired sending notifications become unknown and are never resent automatically; operators must inspect ambiguous delivery before choosing a manual action.
- **L12.** A provider-ended call with a lost call.started event finalizes failed with duration zero. The poll emits call.ended only; it cannot recreate missing start facts.
- **L13.** A provider reporting active forever keeps the call open by refreshing its timeout window. Simulator restart loses its in-memory calls and returns 404 (unknown), allowing timeout reconciliation.
- **L14.** Simulator status has no endedReason/endedAt. Reconciliation uses poll time where provider end facts are absent.
- **L15.** prepare() has no shared deadline; storage put_object has no explicit timeout. A 45-second LLM analysis deadline still stalls that consumer loop until completion or fallback.
- **L16.** CRM lookup requires a customers row for the caller; an unregistered caller returns found: false even if the external CRM would recognize the phone.
- **L17.** CRM contact names remain raw in tool_invocations.result; email is masked, but the stored tool result is not an anonymous record.
- **L18.** Object retention cannot discover orphan objects created before T13, and an upload/delete race can recreate an object after its row is gone. Permanently failing rows keep occupying batch slots; no list-by-prefix sweep exists.
- **L19.** mask_pii_text misses formatted phone numbers and names. LLM prompt quality is unmeasured; llm plus the fake client produces deterministic labels on every call instead of meaningful analysis.
- **L20.** DialFailureRecorder.record still emits call.failed unconditionally on dial give-up. Recovery has the conditional guard, but the separate dial path can still affect a live/terminal call.
- **L21.** A slow dispatcher can dial a job after recovery reset or failed it. Dispatcher and recovery also acquire call/job locks in opposite order; this race is outside the reset-cap change.
- **L22.** After late enrichment, the CRM outcome, sent e-mail/SMS and an existing transcript.json retain the generated summary. Enrichment replaces the call summary and adds missing artifacts; it does not resend follow-ups.

- Cloud adapters run against emulators and local mocks, not real cloud accounts (Pub/Sub, GCS, Stripe and OpenAI-compatible embeddings). Credentials, configuration and real provider behavior still need validation.
- The local embedding model is small: all-MiniLM-L6-v2, 384 dimensions.
- Twilio has no official mock; sms-gateway-mock is our own compatible endpoint.
- No SSO/OIDC or password reset flow; the dashboard is minimal.
- Event ordering is per stream, not per call; non-blocking retries can reorder events. Lifecycle status moves forward only.
- Grafana 11 logs one upstream “xychart already registered” line at start-up.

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

---

## 8. Call workflow traceability (owner's 32-step flow)

This section follows one **inbound** call through the owner's target flow and points at the code that does each
step. Paths follow the rule at the top of this file (relative to `services/` unless they start with `shared/`,
`db/`, `infra/` or `tests/`). Every `file:line` was read in the working tree of branch `feat/workflow-alignment`
on 2026-11-27. Another agent was fixing code at the same time, so the function name is given next to each line
number: if a line moved a little, search for the name.

**Status values:** **matches** = the code does what the step says; **partial** = it is done, but differently or only
in part (the note says how); **gap** = missing or wrong.

**Outbound calls** take a different route for steps 1-7. The call-dispatcher loads the agent config and creates the
`calls` row itself (`call_dispatcher/dispatcher.py:142` `check_and_prepare`, `:182` `start_dialing`), then builds the
assistant and asks Vapi to dial (`:277` `dial`). No `call.received` is emitted for outbound calls (CONTRACTS: "inbound
only"). From step 8 on, the two directions are the same.

### 8a. Sequence diagram

```
 Customer      Vapi / voice-simulator          api (webhooks + Secure Tool Gateway)        Postgres (one tx each)
    |  dials tenant line  |                                  |                                       |
    |-------------------->|  assistant-request ------------->| resolve tenant (trusted mapping)      |
    |                     |                                  | inbox row + calls row (queued) ------>| + call.received
    |                     |<-- {assistant: prompt, model,    | load config (cache) + build_assistant |
    |                     |     voice, tools, server URL} ---|                                       |
    |                     |  status-update ringing --------->| inbox + status ringing -------------->|
    |                     |  status-update in-progress ----->| inbox + once-per-call marker -------->| + call.started
    |  talks  (STT -> LLM inside Vapi; no tool needed -> Vapi answers directly)                      |
    |                     |  tool-calls -------------------->| inbox row per tool call ------------->|
    |                     |                                  | tool_invocations 'requested' -------->| + tool.requested
    |                     |                                  | authorize -> run tool (RAG / commerce) |
    |                     |                                  | row 'succeeded' / 'failed' ---------->| + tool.succeeded / tool.failed
    |<-- TTS answer ------|<-- {results: [...]} -------------|                                       |
    |    (repeat per question)                               |                                       |
    |  hangs up           |  status-update ended ----------->| inbox + once-per-call marker -------->| + call.ended
    |                     |  end-of-call-report ------------>| inbox + call_reports row ------------>| + call.report.received
                                                                                                     |
          outbox-relay (only publisher) -> Redis Streams "domain-events" -> consumer groups ---------+
          (each consumer: its own idempotent transaction = processed_events row + its writes + its outbox events)

  call.started / call.ended / call.transferred --> call-lifecycle  (the only owner of the status: in_progress,
                                                                    forwarding, ended; forward-only, duplicates ignored)
  tool.succeeded ----------------------------> usage-metering      (source_key tool:<invocation_id>) --usage.recorded-->
                                               billing             (open-invoice line)  --billing.usage.accrued-->
  call.report.received ----------------------> call-lifecycle      (conversation + report on calls row, outcome,
                                                                    status finalized | failed) --call.finalized-->
  call.finalized ----------------------------> usage-metering      (source_key voice:<call_id>, talk time only)
                                                 --usage.recorded--> billing --billing.usage.accrued-->
  call.finalized ----------------------------> post-call-processor (transcript + recording -> storage --artifact.stored-->,
                                                                    summary, intent + resolution, CRM update,
                                                                    --notification.requested--> notification
                                                                       --notification.sent | notification.failed-->,
                                                                    callback? --call_job.scheduled--> task-queue
                                                                       --HTTP at due time--> call-dispatcher,
                                                                    --call.post_processed-->)
  call.finalized (outbound, no answer) ------> workflow-engine     (redial job)
  every event -------------------------------> audit-writer        (audit_log, PII masked, terminal)
                                               event-telemetry     (Prometheus counters, terminal)
  dashboard  <-- GET /api/calls, /api/calls/{id}, /api/usage, /api/invoices, /api/billing/accrued
```

### 8b. Call start (steps 1-11)

| Step | Owner's step | What the code does | Where (`file:line` `name`) | Status |
|---|---|---|---|---|
| 1 | Customer calls the business | A real caller dials through Vapi/PSTN. Locally `POST /simulate/inbound` starts a fake inbound call | `voice_simulator/routes.py:93-94` `simulate_inbound_call` | matches (simulated locally) |
| 2 | Customer dials the business phone number | The dialled tenant line travels in `message.call.phoneNumber` / `phoneNumberId`; the simulator fills it from its line table | `voice_simulator/call_session.py:59` `to_vapi_call`, `voice_simulator/phone_lines.py:18` `phone_number_id_for`; read by `api_service/webhooks/normalizer.py:38-57` `read_tenant_line` | matches |
| 3 | Vapi receives the call and sends a request to our backend | Vapi sends `assistant-request` to `POST /webhooks/vapi` (shared secret checked). The handler classifies it ("Request type?") | `api_service/webhooks/routes.py:22-46` `receive_vapi_webhook`; `api_service/webhooks/handlers.py:61-84` `handle`; `api_service/webhooks/classifier.py:30-38`; simulator: `voice_simulator/call_runner.py:40-47` → `voice_simulator/webhook_client.py:94` `request_assistant` | matches |
| 4 | Backend identifies the business | Tenant from TRUSTED data only: our `calls` row by provider id → `metadata.call_id` → `tenant_phone_numbers` by number → by phone-number id. Only `active` tenants. Unknown line → HTTP 403 | `api_service/webhooks/tenant_resolver.py:81-108` `resolve_tenant`; `api_service/webhooks/repository.py:32-54`; `api_service/webhooks/handlers.py:137-140` | matches |
| 5 | Backend retrieves the business-specific agent configuration, prompt and tools | Config loaded through the cache before the call row (gap G2 fixed, T01) | `api_service/webhooks/handlers.py:147` `_handle_assistant_request`; `api_service/webhooks/live_lookup.py:43` `load_default_config`; `api_service/webhooks/call_resolver.py:22` `get_or_create_call`; `shared/voice/assistant_builder.py:40` `build_assistant` | matches (G2 fixed) |
| 6 | Backend registers the call in PostgreSQL | Inbox row, then `calls` row (status `queued`, tenant, tenant line, customer matched by `(tenant_id, phone)`, `agent_config_id`) in one transaction; a duplicate webhook re-uses the row | `api_service/webhooks/handlers.py:137-144` `_handle_assistant_request`; `api_service/webhooks/call_resolver.py:20-38` `get_or_create_call`, `:41-76` `_create_call`; `api_service/webhooks/repository.py:99-119` `insert_call`; `api_service/webhooks/inbox.py:21-39` `save_to_inbox` | matches |
| 7 | Fires `call.received` | Outbox row in the same transaction as the new `calls` row (inbound only) | `api_service/webhooks/call_resolver.py:78-92` | matches |
| 8 | Vapi connects the customer with the AI agent | We answer `{"assistant": ...}`; Vapi plays `firstMessage` and starts the conversation. Simulator: stores the assistant, sends `ringing` then `in-progress` | `api_service/webhooks/handlers.py:154`; simulator `voice_simulator/call_runner.py:47`, `voice_simulator/scenarios/happy_path.py:12-15` | matches (inside Vapi) |
| 9 | Fires `call.started` | `status-update in-progress` → `call.started` (payload from the existing calls row + webhook time), same transaction as the inbox row. The API does NOT write the status. At most once per call: a marker inbox row `call-event:<call id>:call.started` | `api_service/webhooks/call_envelope.py:154` `_handle_status_update`, `:184` `_save_event_once`, `:113` `build_call_started_payload`; `api_service/webhooks/normalizer.py:89` `build_call_event_key` | matches |
| 10 | Call Lifecycle Manager updates the call status | The lifecycle consumer locks the row and sets `in_progress` on `call.started` (+ `started_at`), only if that is a step forward; a duplicate or late event changes nothing | `call_lifecycle/consumer.py:100` `handle_call_started`, `:203` `_can_move_call`; `call_lifecycle/call_status.py:35` `can_move_to`; `call_lifecycle/repository.py:47` `mark_call_in_progress` | matches (G1 fixed) |
| 11 | Audit Logger registers the events | Audit-writer consumes every event (empty `interested_event_types` = all) and stores one masked `audit_log` row per event; terminal (emits nothing) | `audit_writer/consumer.py:41-53` `AuditWriterConsumer`; `audit_writer/repository.py:9-34` `insert_audit_entry` | matches |

### 8c. During the call (steps 12-28; steps 11-26 repeat per question)

Steps 12-15 and 24 happen **inside Vapi** (speech-to-text, the LLM and text-to-speech). Our code only decides what
Vapi gets: `shared/voice/assistant_builder.py:110-140` `build_assistant` builds the system prompt (tenant prompt +
customer name + call reason), `model` (provider `openai`, `llm_model` from the config, the tool list), `voice`
(`voice_id`), `server` (our `/webhooks/vapi` URL + secret) and `serverMessages`; `:15-89` `TOOL_DEFINITIONS` are the
JSON schemas the LLM reads to decide when to call a tool; `:94-107` `build_tool_list` keeps only the config's
`enabled_tools`. **The voice-simulator fakes Vapi without any STT or LLM:** each scenario is a fixed script. Lines
are added as text (`voice_simulator/call_session.py:117-123` `assistant_says` / `user_says`), and the "LLM decision"
to call a tool is hard-coded in the script (e.g. `voice_simulator/scenarios/happy_path.py:24-36` always calls
`get_customer_profile` for inbound callers, then `search_knowledge_base`). The scenario is picked from the call
reason (`voice_simulator/scenarios/factory.py:40-60` `choose_scenario_name`).

| Step | Owner's step | What the code does | Where (`file:line` `name`) | Status |
|---|---|---|---|---|
| 12 | Customer starts talking | Vapi. Simulator: `user_says(...)` | `voice_simulator/call_session.py:121-123` | matches (inside Vapi) |
| 13 | Vapi converts speech to text | Vapi STT; the simulator writes text directly | — (no code of ours) | matches (inside Vapi) |
| 14 | LLM understands the query | Vapi runs the model we configured in `assistant.model` | `shared/voice/assistant_builder.py:130-135` | matches (inside Vapi) |
| 15 | No tool needed → agent responds directly | Vapi answers without calling us. Simulator: `assistant_says(...)` | `voice_simulator/call_session.py:117-119` | matches (inside Vapi) |
| 16 | Tool needed → Vapi sends a tool request to our backend | `tool-calls` webhook → TOOL_ENVELOPE → `ToolCallRequest` objects (arguments may be a dict or JSON text) | `api_service/webhooks/handlers.py:78-79`, `:113-129` `_handle_tool_envelope`; `api_service/webhooks/tool_envelope.py:32-46` `read_tool_calls`; simulator `voice_simulator/webhook_client.py:101` `call_tool` | matches |
| 17 | Backend registers the tool invocation | One inbox row per tool call (dedupe key `<call>:tool:<toolCallId>`), then a `tool_invocations` row with status `requested`. A repeated tool call id stops here and gets the stored answer | `api_service/webhooks/handlers.py:121-123`; `api_service/tools/gateway.py:105-110` `run_tool_call`, `:215-233` `_save_requested` | matches |
| 18 | Fires `tool.requested` | Outbox row in the same transaction as the `requested` row, BEFORE the tool runs | `api_service/tools/gateway.py:227-232` | matches |
| 19 | Backend validates permissions and executes the tool | Authorize: tenant permission row (fail closed) AND tool enabled in the call's agent config; denied → `not_authorized`. Execute with an 8 s timeout; the tool gets the trusted `tenant_id` and `tool_invocation_id` (idempotency key for side effects) | `api_service/tools/gateway.py:113-125`, `:127-129`, `:175-202` `_execute`; `api_service/tools/authorization.py:46-64` `decide_tool_access`, `:92-100` `authorize` | matches |
| 20 | Tool retrieves info from RAG, Shopify/commerce, CRM or another API | CRM read through CrmProvider (gap G7 fixed, T06/T12) | `api_service/tools/lookup_crm_contact.py:44` `LookupCrmContactTool`; `shared/crm/base.py:38` `CrmProvider`; `shared/crm/factory.py:12` `create_crm_provider` | matches (G7 fixed) |
| 21 | Backend saves the tool result | `tool_invocations` → `succeeded` (result) or `failed` (error), only if the stuck-tool sweep has not closed it already | `api_service/tools/gateway.py:235-245` `_save_succeeded`, `:253-263` `_save_failed` | matches |
| 22 | Fires `tool.succeeded` or `tool.failed` | Outbox row in the same transaction as step 21 | `api_service/tools/gateway.py:246-251`, `:264-269` | matches |
| 23 | Backend returns the result to Vapi | `{"results": [{"toolCallId", "result": "<json string>"}]}` (or `error`) in the HTTP response; never waits for the bus | `api_service/tools/gateway.py:67-73`, `:139-144`; `api_service/webhooks/handlers.py:128-129` | matches |
| 24 | Vapi responds to the customer | Vapi LLM + TTS with `assistant.voice`. Simulator turns the result into a sentence | `shared/voice/assistant_builder.py:136`; simulator `voice_simulator/scenarios/base.py:45-57` `search_knowledge`, `voice_simulator/scenarios/happy_path.py:35-36` | matches (inside Vapi) |
| 25 | Audit Logger registers the tool execution | `tool.requested` / `tool.succeeded` / `tool.failed` reach the audit-writer like every event | `audit_writer/consumer.py:47-53` | matches |
| 26 | Usage Metering records billable tool usage | `tool.succeeded` → rated `tool_call` row, `source_key = tool:<tool_invocation_id>` (UNIQUE). `tool.failed` is not billable (metric only) | `usage_metering/consumer.py:85-93` `handle_tool_succeeded`, `:95-101` `handle_tool_failed`; `usage_metering/repository.py:32-64` `insert_usage_record` | matches |
| 27 | Fires `usage.recorded` | Only when the insert was new; same transaction; money as decimal strings | `usage_metering/consumer.py:108-142` `_record_usage` | matches |
| 28 | Billing updates the business's accrued charges (`billing.usage.accrued`) | Adds `total_cost` to the tenant's OPEN invoice for the period (upsert) + one `billing_line_items` row (UNIQUE `source_key`) + `billing.usage.accrued` (amount + new invoice subtotal), one transaction | `billing/consumer.py:66-114` `handle_event`; `billing/repository.py:33-62` `add_amount_to_open_invoice`, `:65-94` `insert_line_item`; `billing/accrual.py:18-33` | matches |

### 8d. Call end

| Step | Owner's step | What the code does | Where (`file:line` `name`) | Status |
|---|---|---|---|---|
| E1 | Customer hangs up | Vapi. Simulator: `end_call` sends the hang-up, waits, then sends the report | `voice_simulator/scenarios/base.py:59-75` `end_call` | matches |
| E2 | Vapi sends a call-ended webhook (`status-update` `ended`) | CALL_ENVELOPE path | `voice_simulator/scenarios/base.py:71`; `api_service/webhooks/handlers.py:172-192` `_handle_call_envelope`; `api_service/webhooks/call_envelope.py:168-169` | matches |
| E3 | Backend registers the webhook (inbox) | Inbox row (UNIQUE `provider, provider_event_key`, secrets redacted); a duplicate stops here; `{"ok": true}` only after commit | `api_service/webhooks/handlers.py:180-184`; `api_service/webhooks/inbox.py:21-39`; dedupe key `api_service/webhooks/normalizer.py:83-86` `build_dedupe_key` | matches |
| E4 | Fires `call.ended` | `call.ended` (hang-up facts: reason, time) in the same transaction as the inbox row; the API does NOT write the status. At most once per call (marker `call-event:<call id>:call.ended`) | `api_service/webhooks/call_envelope.py:179` `_handle_hang_up`, `:184` `_save_event_once` | matches |
| E5 | Lifecycle sets status ENDED | The lifecycle locks the row and sets `ended` (+ `ended_at`, `ended_reason`) only if that is a step forward (never after `finalized` / `failed`) | `call_lifecycle/consumer.py:108` `handle_call_ended`, `:203` `_can_move_call`; `call_lifecycle/repository.py:79` `mark_call_ended` | matches (G1 fixed) |
| E6 | Audit logs | `call.ended` → `audit_log` | `audit_writer/consumer.py:47-53` | matches |
| E7 | Vapi sends the end-of-call report | `end-of-call-report` with reason, times, duration, summary, transcript, recording URL, messages | simulator `voice_simulator/scenarios/base.py:77-101` `send_end_of_call_report`; `api_service/webhooks/handlers.py:186-188` | matches |
| E8 | Backend saves the report (`call_reports`) | Closes an open transfer first, then inserts `call_reports` (UNIQUE `(tenant_id, call_id)`); a second report emits nothing | `api_service/webhooks/call_envelope.py:183-212` `_handle_end_of_call_report`, `:85-103` `build_call_report_payload`; `api_service/webhooks/repository.py:182-207` `insert_call_report`; `db/migrations/015_post_call_processing.sql` | matches |
| E9 | Fires `call.report.received` | Payload = the report + `call_report_id`; same transaction | `api_service/webhooks/call_envelope.py:214-217` | matches |
| E10 | Lifecycle finalizes when the required information is available | Missing report finalized from call.ended facts; forwarding reconciled; late report enriches (G3, G4 fixed; T05/T10/T15) | `call_dispatcher/reconciliation.py:264` `reconcile_calls`; `call_dispatcher/call_repository.py:100` `mark_reports_missing`; `call_dispatcher/voice_providers/status_poll.py:44` `poll_call_status`; `call_lifecycle/consumer.py:192` `handle_call_report_missing`; `call_lifecycle/report_timeout.py:8` `duration_from_ended_facts`; `post_call_processor/late_report.py:40` `LateReportStep` | matches (G3, G4 fixed) |
| E11 | Fires `call.finalized` | Follow-up event in the same transaction (customer, job, direction, outcome, duration, reason, summary, tool count) | `call_lifecycle/finalizer.py:65-80` | matches |

### 8e. After the call

| Step | Owner's step | What the code does | Where (`file:line` `name`) | Status |
|---|---|---|---|---|
| A1 | Usage Metering calculates final call consumption without double counting tool usage | `call.finalized` → ONE voice row `voice:<call_id>` priced per second; `tool_call_count` is ignored on purpose (tools were billed one by one in step 26); a replay hits the same `source_key` | `usage_metering/consumer.py:74-83` `handle_call_finalized` (rule in the docstring `:19-25`); `tests/test_usage_metering_no_double_count.py` | matches |
| A2 | Registers usage in PostgreSQL | `usage_records` insert, `ON CONFLICT (source_key) DO NOTHING` | `usage_metering/repository.py:32-64` | matches |
| A3 | Fires `usage.recorded` | Same as step 27 | `usage_metering/consumer.py:127-142` | matches |
| A4 | Billing calculates charges | The PRICE is calculated by usage-metering with the tenant's rate card; billing never re-prices (diagram rule "Billing consumes only rated usage") and only adds `total_cost` | `usage_metering/pricing.py:74-94` `price_voice_call` / `price_tool_call`; `usage_metering/rate_card.py`; `billing/consumer.py:66-104` | matches (pricing lives in metering, by design) |
| A5 | Updates the billing ledger for the next invoice | Open invoice subtotal + line item (as step 28); the scheduler's `close_billing_period` later finalizes the invoice and charges it | `billing/repository.py:33-94`; `billing/invoicing.py:98` `close_billing_period` | matches |
| A6 | Fires `billing.usage.accrued` | Once per new line item | `billing/consumer.py:108-114`; `billing/accrual.py:18-33` | matches |
| A7 | Post-call processor stores transcript and recording references | Own follow-up event and short transaction (gap G9 fixed, T11) | `post_call_processor/finalized.py:13` `handle_call_finalized`; `post_call_processor/artifacts/archive_step.py:19` `ArtifactArchiveStep` | matches (G9 fixed) |
| A8 | Generates / registers the summary | LLM analyzer selectable, keyword fallback (gap G8 fixed, T07/T14) | `post_call_processor/analysis/llm_analyzer.py:141` `LlmCallAnalyzer`; `post_call_processor/analysis/factory.py:20` `create_call_analyzer`; `shared/llm/factory.py:11` `create_llm_client` | matches (G8 fixed) |
| A9 | Identifies intent + resolution status | Analysis in prepare(), outside the transaction (G8, G9 fixed; T11/T14) | `post_call_processor/processor.py:56` `PostCallProcessor`; `post_call_processor/analysis/llm_analyzer.py:141` `LlmCallAnalyzer` | matches (G8, G9 fixed) |
| A10 | Updates the CRM if required | CrmProvider called outside the transaction (G7, G9 fixed; T06/T11) | `post_call_processor/crm_update.py:21` `CrmUpdateStep`; `shared/crm/mock_http_provider.py:38` `MockHttpCrmProvider` | matches (G7, G9 fixed) |
| A11 | Fires `notification.requested` if required | Plan (pure function): failed → support alert; transferred → support note + customer summary; else customer summary (e-mail, else SMS); one event per notification | `post_call_processor/processor.py:204-224` `request_follow_up_notifications`; `post_call_processor/notifications.py:40-65` `plan_notifications`, `:104-120` `request_notifications` | matches |
| A12 | Notification Module sends | pending → sending → sent/failed outside the transaction (gap G6 fixed, T09) | `notification_service/consumer.py:44` `NotificationConsumer`; `notification_service/repository.py:17` `claim_notification_for_sending`; `notification_service/stuck_sweep.py:36` `StuckNotificationSweeper`; `db/migrations/019_notification_delivery_state.sql:1` | matches (G6 fixed) |
| A13 | Fires `notification.sent` / `notification.failed` | Status update + follow-up event, same transaction; a failure is stored, not retried | `notification_service/consumer.py:142` `_record_result` | matches |
| A14 | Callback required → scheduled call via Cloud Tasks | Only `completed` calls that need a callback (not opted out, not already booked by the `schedule_callback` tool, not itself a callback): `schedule_call_job` (key `callback:<call_id>`) → `call_job.scheduled` → task-queue (Redis sorted set = Cloud Tasks twin) → at the due time `POST /tasks/dial-call-job` → dispatcher | `post_call_processor/processor.py:151-171` `book_callback_if_needed`; `post_call_processor/callbacks.py:50-68` `decide_callback`, `:109-132` `schedule_callback`; `shared/scheduling/call_scheduler.py:51`; `task_queue/consumer.py:43-60`; `task_queue/delivery.py:134` `deliver_one`; `call_dispatcher/routes.py:44`; `call_dispatcher/dispatcher.py:116-137` | matches (Cloud Tasks simplified) |
| A15 | Observability records metrics and errors throughout | Every consumer: one trace span per event, `EVENTS_CONSUMED` / processing time / end-to-end age, dead letter on final failure; event-telemetry counts every event; a `metrics.py` per service; 12 Prometheus alert rules | `shared/events/base_consumer.py:231-269` `_handle_once`, `:271` `_dead_letter`; `event_telemetry/consumer.py:101-165`; `post_call_processor/metrics.py`; `infra/prometheus/alert_rules.yml` | matches |
| A16 | Audit Logger registers all material events | Every event, including `call.finalized`, `usage.recorded`, `billing.usage.accrued`, `artifact.stored`, `notification.*`, `call.post_processed` | `audit_writer/consumer.py:41-53`; timeline `api_service/calls/routes.py:60` `get_call_timeline` | matches |
| A17 | Business dashboard shows call history, summary, usage and charges | Calls table with summary, intent, resolution, tool count and cost (voice + tools from `usage_records`); call details; usage ledger; invoices; accrued charges of the open period | `api_service/dashboard/static/dashboard.html:97-114` (`TABLES`), `:195` `loadCallDetails`, `:220-222` `loadAccruedCharges`; `api_service/calls/repository.py:19-30` `CALL_OVERVIEW_SELECT`; `api_service/billing/routes.py:83-96` `accrued_charges` | matches |

Not in the owner's flow but emitted: `call.post_processed` (`post_call_processor/processor.py:226-249` `emit_post_processed`), the
summary of what the post-call processor concluded, and (during a transfer) a live human-handoff e-mail to support:
the post-call processor also consumes `call.transfer_requested` (`post_call_processor/handoff.py`, wired in
`post_call_processor/consumer.py`). This was being added by another agent while this section was written.

### 8f. Remaining gaps

- **G1 - Call status has two writers (steps 10, E5). FIXED (option b).** The call-lifecycle worker is now the
  only writer of `in_progress`, `forwarding`, `ended` and `finalized` / `failed`-on-finalize. It locks the row and
  moves only forward (`call_lifecycle/call_status.py` `can_move_to`, order `queued < ringing < in_progress <
  forwarding < ended < finalized | failed`; `tests/test_call_status.py`). The API only records the webhook and emits
  `call.started` / `call.ended`, at most once per call thanks to a marker inbox row `call-event:<call id>:<event>`
  (`api_service/webhooks/call_envelope.py` `_save_event_once`; the webhook's own dedupe key contains the timestamp,
  so it alone would let a repeated status through). `ringing` stays an API write: a raw provider fact with no event
  in the owner's flow, only from `queued`, used by the silent-call timeout. The dispatcher still marks `failed` in
  the same transaction as `call.failed` (it is the "already reported" marker for the next reconcile run).
  `reconcile_calls` reads the API's markers, so a call whose `call.started` / `call.ended` the lifecycle has not
  processed yet is not failed as silent (`call_dispatcher/repository.py` `fail_calls_missing_webhooks`).
- **G2 - FIXED (T01).** The default configuration is loaded once through the cache before registering the inbound call; the call stores the same config id offered to Vapi.
- **G3 - FIXED (T05/T10/T15).** The provider is polled, ended calls without reports emit call.report.missing and finalize from locked ended facts; a late report enriches without another finalization or voice charge.
- **G4 - FIXED (T05).** Silent forwarding calls use the same reconciliation window as in_progress calls.
- **G5 - FIXED (T08).** Agent configs carry model and voice provider fields. The README manual Vapi checklist covers steps 12–15 and 24; the local simulator still scripts the conversation.
- **G6 - FIXED (T09).** Notifications commit pending, claim sending, perform delivery outside transactions and record the result in a second short transaction. Stuck sending is marked unknown without resending.
- **G7 - FIXED (T06/T11/T12).** One shared CrmProvider supports the in-call lookup_crm_contact tool and post-call outcome writes.
- **G8 - FIXED (T07/T14).** CALL_ANALYZER_PROVIDER=llm selects LlmCallAnalyzer with a masked prompt, bounded structured response and keyword fallback; keyword remains the default.
- **G9 - FIXED (T04/T11).** call.finalized performs database-only fan-out; artifacts, analysis and CRM each prepare network work outside the consumer transaction and commit under short locks.

---

## 9. Structure audit (SOLID / factory / beginner-readability)

**Scope.** `services/` and `shared/` (about 24k lines of Python), concentrating on the files changed on
`feat/workflow-alignment` and the 30 largest files. Long functions, deep nesting and SQL outside `repository.py` were
found with a small `ast` script, then every finding was read by hand. Nitpicks (names, formatting, one-line helpers)
are left out. The audit itself changed no code; a later behavior-preserving pass fixed S2, S3, S5 (partly), S6 and S8
and deferred S4 (see **Status** in the table and "Fix pass" below).

**Overall.** The structure is good for a teaching codebase. Almost every service follows the same layout
(`main.py`, `consumer.py`, `repository.py` = SQL only, small pure-logic modules, `metrics.py`). Every external system
the diagram names has an interface + factory + local twin (voice, commerce, payment, e-mail, SMS, storage, task queue,
event bus, embeddings, call analyzer, CRM updater). No functions are huge, there is almost no metaprogramming, and
comprehensions are simple. The findings below are the places where one part breaks the pattern the rest follows.

**Priority:** **High** = it confuses the ownership of data or the workflow; **Medium** = a clear SOLID or consistency
break that a first-year student would trip over; **Low** = worth fixing when the file is touched anyway.

| # | Where (`file:line`, as found by the audit) | Issue | Simple fix / **Status** | Priority |
|---|---|---|---|---|
| S1 | `api_service/webhooks/repository.py:130-174` and `call_lifecycle/repository.py:38-97` | **Two writers for the same column** (`calls.status` → `in_progress` / `ended`). The API decides and the lifecycle repeats it as a no-op (gap G1). A reader cannot tell which service owns the call state | Choose one owner. **Fixed** the other way round (owner's workflow): the lifecycle owns every live status, the API's `mark_call_in_progress` / `mark_call_forwarding` / `mark_call_ended` are deleted; see G1 | High |
| S2 | `event_telemetry/consumer.py:118-163` `record_event_metrics` | **Giant `if/elif` chain** (13 branches, 65 lines) on `event.event_type`, while `call_lifecycle/consumer.py:63-73`, `usage_metering/consumer.py:65-69` and `workflow_engine/dispatch_table.py:33-38` use a dispatch table. Adding an event means editing the middle of a long function | One small function per event type + a dict `{EventType.CALL_FAILED: count_call_failed, ...}`; `record_event_metrics` keeps the common counters and looks up the extra one. **Fixed:** 13 `count_*` functions + the `EXTRA_COUNTERS` table (`event_telemetry/consumer.py:156`); same metrics and labels; `tests/test_event_telemetry.py` checks every table entry | Medium |
| S3 | `call_lifecycle/consumer.py`, `usage_metering/consumer.py`, `workflow_engine/dispatch_table.py`, `notification_service/consumer.py:77-80`, `event_telemetry/consumer.py:118` | **Three different dispatch styles** for the same job: dict built in `__init__`, module-level `WORKFLOW_HANDLERS`, and `if/elif` | Pick one (the module-level table in `workflow_engine/dispatch_table.py` is the easiest to read) and use it in every consumer with more than one event type. **Fixed:** one convention, the "dispatch table" (see "Fix pass" below); the `if/elif` in `event_telemetry` is gone. The single `if ALERT_RAISED / else` in `notification_service/consumer.py` and `post_call_processor/consumer.py` is a two-way choice, not a dispatch, and is left as is | Medium |
| S4 | `call_dispatcher/repository.py` | Dispatcher persistence mixed jobs, calls, dial attempts, eligibility, and recovery | **Fixed with compatibility:** SQL is now in `call_job_repository.py`, `call_repository.py`, `dial_attempt_repository.py`, and `eligibility_repository.py`. Explicit `DispatchRepository` forwarding methods preserve existing callers and transaction ownership. Offline facade/dispatch regression tests exercise tenant arguments, settlement, and rollback; local runtime checks are recorded in the guide assessment | Medium |
| S5 | `outbox_relay/relay.py:83-200` | **SQL mixed with relay logic** (7 statements, no `repository.py` in this service); the dead-letter INSERT at `:174` duplicates `shared/events/base_consumer.py:271-287` `_dead_letter` | Add `outbox_relay/repository.py` (`lock_unpublished_batch`, `mark_published`, `record_failed_attempt`, `quarantine`, `count_backlog`) and one shared `insert_dead_letter(connection, ...)` helper used by both. **Fixed (repository):** `outbox_relay/repository.py` holds all 8 statements word for word (also the cleanup `DELETE` from `cleanup.py`); `relay.py` and `cleanup.py` have no SQL left. **Not shared (on purpose):** the two dead-letter INSERTs are NOT the same: the consumer keeps the tenant only if it still exists (`(SELECT id FROM tenants WHERE id = $6)`) and writes outside a transaction, the relay copies the outbox row's `tenant_id` as is inside its transaction. Merging them would change one statement, so each stays in its own module (documented in `outbox_relay/repository.py::insert_dead_letter`) | Medium |
| S6 | `call_dispatcher/scenarios.py:14-33` `choose_scenario` and `voice_simulator/scenarios/factory.py:40-60` `choose_scenario_name`; `call_dispatcher/voice_providers/base.py:28` | **The same rule in two places, with different results**: the dispatcher checks "transfer" before "ticket" and treats "delay" as order status, the simulator checks "ticket" first and ignores "delay". A simulator-only `scenario` field also leaks into the provider-neutral `OutboundCallRequest` (`dispatcher.py:301`) | Delete the dispatcher copy and the `scenario` field; the simulator already reads the call reason from the assistant / metadata and picks the script itself. **Fixed:** `call_dispatcher/scenarios.py` and `OutboundCallRequest.scenario` are gone; the dispatcher no longer sends `scenario` (the simulator API still accepts it as optional). ONE rule is left: `voice_simulator/scenarios/factory.py:53` `scenario_for_reason`, written in the dispatcher's order (transfer before ticket, "delay" = order status) with "no-answer" checked last, so outbound calls pick exactly the scenario the old pair picked. `find_order_id` moved to `call_dispatcher/call_reason.py`. Tests: `tests/test_choose_scenario.py` (incl. a round trip `build_assistant` -> `CallSession.call_reason`). Only difference: a reason with a line break is read up to the first line, as the simulator always did for its own fallback | Medium |
| S7 | `post_call_processor/processor.py:81-131` `process` | **External I/O inside the consumer transaction with a row lock** (storage upload, recording download, CRM HTTP), see gap G9. Same pattern as open finding F24 in `notification_service/consumer.py:97-132` | **Fixed:** T11: database-only finalized fan-out, independent artifact/analysis/CRM prepare steps and short commit transactions (G9). | Medium |
| S8 | `workflow_engine/campaign_workflows.py:78-166` `handle_campaign_created` (89 lines); `billing/invoicing.py:133-211` `_finalize_invoice` (79); `workflow_engine/redial_workflows.py:114-190` `handle_call_finalized` (77); `api_service/transfers/service.py:51-117` `request_transfer` (67) | **Long functions** (> 60 lines) that each do several steps in a row | Extract the loop body / each step into a named helper: e.g. `schedule_campaign_customer(...)` for the per-customer loop, `create_payment_for_invoice(...)` for the second half of `_finalize_invoice`. **Fixed** (same statements, same order, same transaction boundaries; every helper takes the caller's `connection`): `campaign_workflows.py` `schedule_campaign_customer` / `_schedule_campaign_call` / `_mark_campaign_launched`; `invoicing.py` `_save_finalized_invoice` / `_create_payment_for_invoice` (both called inside the one `transaction()` block); `redial_workflows.py` `_customer_blocks_redial` / `_schedule_redial_job`; `transfers/service.py` `_find_existing_transfer` / `_find_race_winner` / `_save_transfer_requested_event`. Every one of the four is now under 50 lines | Medium |
| S9 | `api_service/tools/gateway.py:146-156` `already_recorded` | **Dead code**: no caller anywhere (the duplicate check happens inside `run_tool_call` via `_save_requested` returning `None`). (`notification_templates.py::human_handoff_message` looked unused during the audit but is now used by the new `post_call_processor/handoff.py`.) | Delete `already_recorded`. **Fixed:** deleted | Low |
| S10 | `call_lifecycle/consumer.py:54-55`, `:191-197` `handle_tool_result`; `:88-95` `handle_call_received`; `:167-171` `handle_transfer_requested` | **Subscriptions that do nothing but log**. `tool.succeeded` / `tool.failed` are the most frequent events, and the lifecycle reads, locks (`processed_events`) and commits each one for a debug log line | Remove `TOOL_SUCCEEDED` / `TOOL_FAILED` from `interested_event_types` (and from the CONTRACTS consumers table); keep `call.received` only if it starts doing something. **Fixed:** tool subscriptions + `handle_tool_result` removed, CONTRACTS updated (`call.received` / `call.transfer_requested` kept: they log + count) | Low |
| S11 | `shared/events/event_types.py:33`, `:61` | **Stale comments**: `notification.requested` "call lifecycle / workflow / others" and `artifact.stored` "call lifecycle / API". Since this branch they come from the post-call processor | Update the comments to "post-call processor / workflow engine" and "post-call processor / API". **Fixed** (and the CONTRACTS producer of `notification.requested` is now "post-call-processor / workflow-engine": the notification service never emits it) | Low |
| S12 | `post_call_processor/__init__.py:4-11`, `post_call_processor/processor.py:8-15`, `usage_metering/consumer.py:19-25`, `billing/consumer.py:12`, `billing/accrual.py:4` | **Conflicting step numbers in comments**: "step 22" = store transcript, "steps 16-18 (after the call)", "steps 19-21"... These numbers do not match the owner's flow (section 8) or each other | Use step NAMES ("after the call: store artifacts") or the ids from section 8 (A7, A8, ...). **Fixed:** every comment in `post_call_processor/`, `usage_metering/`, `billing/` and the CONTRACTS post-call table now uses the section-8 ids (steps 26-28 during the call, A1-A14 after it) | Low |
| S13 | `api_service/dependencies.py` | Authentication dependencies contained SQL | **Fixed:** active API-key lookup and tenant-existence queries moved to `tenants/repository.py`. Hashing lives in `shared/security/api_keys.py`, avoiding a tenant-service dependency on HTTP wiring | Low |
| S14 | `billing/consumer.py`, `billing/invoicing.py` | Consumer built HTTP jobs; invoice closing also charged/reconciled payments | **Fixed:** `billing/main.py::create_billing_worker` composes dependencies and the router. `payments/payment_charger.py::PaymentCharger` owns charge/reconcile; `InvoiceCloser` keeps compatibility delegates and existing transaction boundaries | Low |
| S15 | `shared/events/event_bus.py` | Event-bus interface, implementation, and selection were mixed | **Fixed:** `base.py`, `redis_stream_event_bus.py`, and `factory.py`; legacy module re-exports remain. Pub/Sub depends on the abstraction and stays optional/lazy. Poison-envelope and deep-JSON delivery tests cover the split | Low |
| S16 | `shared/voice/assistant_builder.py`, `api_service/tools/registry.py` | Advertised tool contract and implementation registration could drift; provider names are hard-coded | **Fixed:** T08: shared tool catalog parity validation plus llm_provider / voice_provider fields; build_assistant uses both. Real Vapi checklist in README. | Low |
| S17 | `api_service/agent_configs/service.py::update_config` | Content versioning and default-selection steps were deeply nested | **Fixed:** `_save_content_changes` and `_apply_default_selection` run inside the original transaction. Regression tests cover no-op changes, activation, clearing defaults, wrong tenant, and duplicate-name rollback | Low |
| S18 | `voice_simulator/scenarios/base.py:104-125` `find_first_article` | **Defensive guessing**: tries four result shapes (`articles`, `results`, `items`, `matches`) although the tool's shape is fixed (`api_service/tools/search_knowledge_base.py:51-53`) | **Fixed:** T08: find_first_article reads result["articles"] only; no alternate-shape guessing. | Low |

**Fix pass: the dispatch-table convention (S2 / S3).** Every consumer that handles more than one event type picks
its handler from a **dispatch table**: a plain `dict` from event type to one small handler, looked up once in
`handle_event`; no consumer picks its handler with an `if/elif` chain any more. The table lives where its handlers live:

- handlers that are **methods** (they need `self`: settings, a finalizer, a rate card) -> the dict is built in
  `__init__` as `self.handlers` (`call_lifecycle/consumer.py`, `usage_metering/consumer.py`). This is the default.
- handlers that are **plain functions** with no state -> the same dict at module level:
  `workflow_engine/dispatch_table.py::WORKFLOW_HANDLERS` (its keys are also the subscription list) and
  `event_telemetry/consumer.py::EXTRA_COUNTERS` (`record_event_metrics` stays a plain function so tests can call it).

Both are the same idea; adding an event = one handler + one line in the table. `task_queue/commands.py:35-41`
(three `if`s that map an event to a command) is a candidate for the same table when that file is next touched.

**Leftover references to the moved modules** (`services/call_lifecycle/artifacts`, `services/call_lifecycle/notification_templates.py`):
none in Python code, tests, compose or Prometheus config (`grep` over `services/`, `shared/`, `tests/`, `scripts/`,
`docker-compose.yml`, `infra/`). The directory `services/call_lifecycle/artifacts/` no longer exists. Old `.pyc` files
may still sit in `services/call_lifecycle/__pycache__/`; they are harmless and git-ignored. The only stale references
were in this document (rows 26, 33, 53 and 84) and are fixed above, and in the two comments of S11.

**Checked and fine:** every repository except S4 / S5 / S13 is SQL only; every external system has an interface +
factory (the recording download in `post_call_processor/artifacts/recording_downloader.py` uses `httpx` directly,
which is fine because it is a plain allow-listed HTTP GET, not a provider); the `lambda`s are one-line factories or
sort keys; no `eval`, `exec`, `setattr` or dynamic imports outside the two lazy optional-dependency imports in the
storage and event-bus factories.

## 10. Repository structure follow-up (2026-11-30)

The supplied production repository guide was applied across the current Python
repository. See [REPOSITORY_GUIDE_REVIEW.md](REPOSITORY_GUIDE_REVIEW.md) for the
section-by-section assessment and current verification scope, and
[CODEBASE_GUIDE.md](CODEBASE_GUIDE.md) for contributor rules. Earlier line-number
references and check counts in this document describe their original snapshots;
formatting and extraction have since moved those lines.

In addition to S4/S13/S14/S15/S17 and the tool-contract portion of S16, API routes
now delegate read/business work to services, webhook inbox SQL and scheduler lock
SQL live in repositories, all runtime classes have purpose documentation, and
repository-wide lint/format/boundary checks plus incremental type checks run through
one verification command. Existing runtime gaps are not marked fixed by these moves.

## 11. Live-path audit and context agent (2026-12-22)

New parts (contract: "Context agent, MCP tools and customer memory" in [CONTRACTS.md](CONTRACTS.md)): the serverless Eve
agent `context_agent/`, the MCP server `services/api_service/mcp_server/`, six live tools, customer memory, policy
articles, inbound e-mail, and policies plus memory in the system prompt of every call.

Bugs found by reading the code against Vapi's published schema and by reproducing them, all fixed with a test:

| Finding | Effect before the fix |
|---|---|
| Call duration was read only from `durationSeconds`, which Vapi does not document | a successful real call was `failed`, duration 0, not billed |
| Webhook secret sent in the removed inline `server.secret` field | the API would refuse Vapi's webhooks with 401 |
| No `transferCall` tool and no `transfer-destination-request` server message | the caller was told to hold and was never transferred |
| No webhook retry plan | one failed end-of-call webhook lost the report |
| Outbound correlation relied on `call.metadata`, which Vapi does not have | a fast webhook could create a second call row |
| A failed dial kept its concurrency slot until its retry, which needed a slot itself | a tenant's outbound calls could stop for good |
| Event deliveries were used up while the database was down | healthy events were dead-lettered after an outage |
| `lookup_order` did not compare the order with the caller | any caller could hear another customer's order of that store |
| An embedding failure ended the search before its full-text fallback | no policy answers during an embedding outage |
| `POST /api/knowledge-articles/reindex` called a missing method | HTTP 500 |
| A NUL character in one tool argument or transcript | the whole webhook failed |
| A lost Redis consumer group was only created at start-up | the worker stood still until a restart |

Known and not changed: recordings are downloaded without Vapi credentials, so a private `recordingUrl` is probably not
archived; an invoice period allows only one currency; `VapiVoiceProvider.find_call_by_idempotency_key` reads only the latest
100 calls. No real Vapi call was made to confirm any of this.
