# Voice Agent - AI Commerce Agent Platform (multi-tenant)

An AI voice agent that **calls customers** (outbound) and **answers their calls** (inbound) for
**many companies (tenants)** at once. During a call it uses tools (knowledge search, orders and
products, tickets, callbacks, transfer to a human) and **saves everything**: every call, every line
of conversation, every tool use, every event, every billable unit.

It implements the full architecture in `Untitled-2026-09-14-2344.excalidraw.svg`
("AI Commerce Agent Platform — Event-driven HLD", Vapi + Google Cloud). Every Google Cloud part has a
local twin behind an interface, so `docker compose up` runs with **no accounts**.
Component-by-component traceability: **`docs/ARCHITECTURE_REVIEW.md`**. Contracts: **`docs/CONTRACTS.md`**.

---

## 1. Big picture

```
 LANE 01 - call initiation & live requests
 ─────────────────────────────────────────
  Business dashboard ──Admin API──► ┌──────────────── api :8010 ────────────────┐ ◄── Vapi / voice-simulator ◄── Customer phone
  (/dashboard, tenant API key)      │ tenant auth, admin API, campaigns,        │     (webhooks: call / tool / live lookup)
                                    │ Request type? ─► tool envelope ─► Secure  │
  commerce-mock ──signed webhook──► │   Tool Gateway (authorize + execute, RAG  │──live lookup──► commerce-mock (orders/products)
  payments      ──signed webhook──► │   on pgvector, commerce, actions)         │
  Alertmanager  ──alert webhook───► │ call envelope / business envelope ─► inbox│──transfer──► Human support (approved number)
                                    └──────────────────────┬────────────────────┘
  scheduler (Cloud Scheduler) ──scheduled HTTP──► call-dispatcher / billing      │ business row + event in ONE transaction
  task-queue (Cloud Tasks)  ──"dial job X" at the right time──► call-dispatcher ──create call──► voice provider
                                                                                 ▼
 LANE 02 - capture every event          PostgreSQL + pgvector (tenant_id on every row): inbox, OUTBOX, calls,
 ─────────────────────────────          tools, tickets, jobs, campaigns, audit, usage, invoices, payments, artifacts refs
                                                                                 │ outbox-relay (only publisher)
                                                                                 ▼
                                Redis Streams "domain-events" (Pub/Sub twin) + DLQ stream/table + replay
 LANE 03 - subscribers (each its own idempotent transaction)
 ──────────────────────────────────────────────────────────
  call-lifecycle   state, history, transfers, transcript artifact -> object storage, call.finalized + notification.requested
  usage-metering   rate unique billable units with tenant rate card -> usage.recorded
  billing          ONLY usage.recorded -> invoices; scheduler closes period -> payment provider -> payment.*
  notification     email / SMS summaries + alert.raised -> ops
  workflow-engine  commerce.* -> call jobs (scheduling interface), campaign.created -> call jobs, payment.failed -> mail
  task-queue       call_job.scheduled/deferred/retry -> delayed command
  audit-writer     every event, PII masked, terminal (emits nothing)
  event-telemetry  every event -> Prometheus (operational telemetry, separate from audit)

  Every service ─► OpenTelemetry traces ─► Jaeger :16686   ─► Prometheus :9090 (+12 alert rules) ─► Alertmanager :9093
                ─► JSON logs with trace_id                  ─► Grafana :3030 dashboard
```

## 2. Services

| Service | Diagram box | What it does |
|---|---|---|
| `api_service` | Application API, Webhook/Event Normalizer, Secure Tool Gateway, Agent Configuration, dashboard | Tenant-authenticated REST API + `/dashboard`; Vapi, commerce, payment and Alertmanager webhooks; live tool gateway |
| `outbox_relay` | Event Processing (outbox relay) | Only publisher: outbox -> Redis Streams; quarantines poison rows into the DLQ |
| `workflow_engine` | Event Processing (workflow handlers) | Commerce events and campaigns -> call jobs via the scheduling interface |
| `scheduler` | Cloud Scheduler | 9 named cron jobs (recovery, dial/call reconciliation, stuck tools, DLQ alerts, retention, billing close, payment reconcile); timer or `POST /jobs/{name}/run` |
| `task_queue` | Cloud Tasks | Redis sorted set of delayed "dial job X" commands, delivered to the dispatcher over HTTP with retries |
| `call_dispatcher` | Call Dispatcher | Eligibility (consent, calling hours in customer timezone, daily quota, concurrency), atomic claim, idempotent dial, reconciliation |
| `call_lifecycle` | Call Lifecycle Manager | Call state, conversation history, transfers, transcript artifacts, finalization |
| `usage_metering` | Usage Metering | Voice + tool ledger, per-tenant rate card, never counts twice |
| `billing` | Billing + Payment provider | Invoices per tenant per month from rated usage only; charges via `PaymentProvider` |
| `notification_service` | Notification Module + Email/SMS provider | Email (SMTP -> Mailpit), SMS (Twilio adapter -> `sms-gateway-mock`), alerts |
| `audit_writer` | Audit Log Writer | Every event, PII masked, terminal consumer |
| `event_telemetry` | Observability (event telemetry) | Counts every event for Prometheus/alerts |
| `commerce_mock` | Commerce / CRM APIs | Fake store (orders, products, customers) + signed webhooks |
| `voice_simulator` | Vapi Voice Runtime | Fake Vapi: inbound/outbound calls, tool calls, transfers |
| `embedding_service` | Embeddings provider | OpenAI-compatible `/v1/embeddings` running all-MiniLM-L6-v2 (384 dims) |
| `sms_gateway_mock` | SMS provider | Twilio-compatible Messages API (local twin) |
| infra | Postgres+pgvector, Redis, SeaweedFS (S3), Jaeger, Prometheus, Alertmanager, Grafana | |

Swappable systems (interface `base.py` + `factory.py` + local implementation): voice, commerce, payment,
email, SMS, storage, task queue, event bus (Pub/Sub adapter optional), embeddings.
The running stack uses the REAL adapters against local twins: Stripe -> `stripe-mock`, Twilio -> `sms-gateway-mock`,
SMTP -> Mailpit (inbox http://localhost:8025), OpenAI embeddings -> `embedding-service` (all-MiniLM-L6-v2),
S3 -> SeaweedFS. `docker compose --profile emulators up -d` adds the Pub/Sub and GCS emulators used by
`tests/integration/`.

## 3. Folder layout

```
shared/        config, database, events (envelope, outbox, bus, base consumer), scheduling (the
               application scheduling interface), task_queue, commerce, storage, embeddings,
               security (redaction, signatures, internal auth), telemetry, voice, tenancy, worker_runner
services/<name>/   one folder per service, split by feature (repository.py = SQL, service/handler = logic)
db/migrations/     001 (original) ... 014 - every change is a NEW file
infra/             prometheus (+alert rules), alertmanager, grafana, object-storage
scripts/           seed data (2 tenants) + end-to-end demo
tests/             unit tests + DB-backed tenant isolation test
docs/              CONTRACTS.md, ARCHITECTURE_REVIEW.md
```

## 4. Run it

```bash
cp .env.example .env                    # once
docker compose up -d --build            # 25 containers (+2 with --profile emulators); migrations run automatically
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/demo_call.py   # 2 tenants, 10 calls, transfer, campaign, commerce call, invoice
.venv/bin/python -m pytest tests -q     # tenant isolation test needs the stack running (else it skips)
```

Open:
- Dashboard: http://localhost:8010/dashboard (log in as `owner@acme.example` / `change-me-now`, tenant `acme`,
  or paste `acme-dev-key`); `viewer@acme.example` is read-only
- API docs: http://localhost:8010/docs (header `X-Api-Key: acme-dev-key`, or `X-Admin-Key` + `X-Tenant-Id`)
- Traces: http://localhost:16686 - pick `commerce-mock`: one trace follows the order-delayed webhook through 13 services
- Metrics + alerts: http://localhost:9090 (Status > Targets, Alerts) · Alertmanager http://localhost:9093
- Grafana: http://localhost:3030 ("Voice Agent overview" dashboard)
- Scheduler: `curl -H 'X-Internal-Token: change-me-internal-token' localhost:8120/jobs`

Demo tenants: **acme** (`acme-dev-key`, line `+15550000001`, store `acme-store`) and **globex**
(`globex-dev-key`, line `+15550000002`, store `globex-store`). Dev keys only - create real ones with
`POST /api/tenants/{id}/api-keys` (platform admin).

Useful:
```bash
docker compose logs -f call-lifecycle notification
docker compose exec postgres psql -U voice voice_agent -c "select tenant_id, status, count(*) from calls group by 1,2"
curl -X POST localhost:8130/simulate/order-delayed -H 'content-type: application/json' \
     -d '{"store_id":"acme-store","customer_phone":"+15550000001","order_id":"ORD-1001"}'
```

## 5. Real phone calls with Vapi

1. Put `VOICE_PROVIDER=vapi`, `VAPI_API_KEY` in `.env`; register each tenant's Vapi number in
   `tenant_phone_numbers` (`phone_number`, `provider_phone_number_id`).
2. Expose the API publicly (e.g. `ngrok http 8010`) and set `PUBLIC_WEBHOOK_URL`.
3. In Vapi set the phone number's server URL to `<PUBLIC_WEBHOOK_URL>/webhooks/vapi` and secret `VAPI_WEBHOOK_SECRET`.
4. `docker compose up -d`, then `POST /api/call-jobs` with a tenant key.

## 6. Production practices used

- **Transactional outbox** - DB change + event in one transaction; only the relay publishes; poison rows quarantined to the DLQ and replayable.
- **Multi-tenancy** - `tenant_id` on every table, event and query; tenant from API key hash, trusted phone-number/call mapping or provider-account mapping, never from caller data; isolation test.
- **Idempotency everywhere** - inbox dedupe, `processed_events`, unique usage/billing source keys, tool side-effect keys, call-job idempotency keys, dial idempotency keys, payment idempotency keys.
- **No duplicate dials** - job saved as `dialing` with an idempotency key before the provider call; `reconcile-dials` asks the provider before redialling.
- **Eligibility** - do-not-call/consent, calling hours in the customer's timezone, daily quotas, concurrency limits.
- **Live path** - synchronous tools, cached assistant config, tool authorization per tenant + agent config, `tool.requested` before and `tool.succeeded/failed` after; never waits for the bus.
- **Reliability** - at-least-once delivery, retries with back-off, DLQ + replay, stuck-tool sweep, missed-webhook reconciliation, task re-delivery safety net, advisory-locked cron jobs.
- **Security** - HMAC-signed provider webhooks, constant-time secret compares, internal token for service-to-service HTTP, hashed API keys, secrets + PII redacted in inbox/audit/logs, non-root containers.
- **Observability** - traces across every service (context travels in events and HTTP), Prometheus metrics in every service, 12 alert rules -> Alertmanager -> `alert.raised` -> notifications, Grafana dashboard, JSON logs with `trace_id`, health endpoints on every service.

## 7. Known limitations

- Cloud adapters (Pub/Sub, GCS, Stripe, OpenAI-compatible embeddings) run against local emulators / mocks, not real
  accounts; switching needs only credentials + base URLs. Twilio has no official mock, so `sms-gateway-mock` is ours.
- `reconcile-calls` fails silent calls by timeout only; it does not poll the provider for the call status.
- Retention deletes artifact rows, not the stored objects.
- No SSO/OIDC or password-reset flow; the dashboard is intentionally minimal.
- Event ordering is per stream, not per call (non-blocking retries can reorder a retried event); consumers guard
  against going backwards in status.
- Grafana 11 logs one upstream "xychart already registered" line at start-up (harmless).
