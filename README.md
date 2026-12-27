# Voice Agent - AI Commerce Agent Platform (multi-tenant)

An AI voice agent that **calls customers** (outbound) and **answers their calls** (inbound) for
**many companies (tenants)** at once. During a call it uses tools (knowledge search, orders and
products, tickets, callbacks, transfer to a human) and **saves everything**: every call, every line
of conversation, every tool use, every event, every billable unit.

It implements the full architecture in `Untitled-2026-09-14-2344.excalidraw.svg`
("AI Commerce Agent Platform — Event-driven HLD", Vapi + Google Cloud). Every Google Cloud part has a
local twin behind an interface, so `docker compose up` runs with **no accounts**.
Component-by-component traceability: **`docs/ARCHITECTURE_REVIEW.md`**. Contracts: **`docs/CONTRACTS.md`**.

New to the code? Start with the [codebase guide](docs/CODEBASE_GUIDE.md),
[service ownership map](services/README.md), [shared building blocks](shared/README.md),
and [test index](tests/README.md). Each service has a README explaining its entry points.
The [repository guide assessment](docs/REPOSITORY_GUIDE_REVIEW.md) records the structure
improvements and remaining limits against the supplied engineering guide.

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
 ─────────────────────────────          call_reports, tools, tickets, jobs, campaigns, audit, usage, invoices, payments, artifact refs
                                                                                 │ outbox-relay (only publisher)
                                                                                 ▼
                                Redis Streams "domain-events" (Pub/Sub twin) + DLQ stream/table + replay
 LANE 03 - subscribers (each its own idempotent transaction)
 ──────────────────────────────────────────────────────────
  call-lifecycle   call.started/ended -> status; call.report.received -> conversation + finalize -> call.finalized
  post-call-proc.  call.finalized -> transcript/recording -> object storage, summary, intent + resolution,
                   CRM update, notification.requested, callback job (scheduling interface) -> call.post_processed
  usage-metering   rate unique billable units with tenant rate card -> usage.recorded
  billing          ONLY usage.recorded -> open-invoice line -> billing.usage.accrued; scheduler closes period
                   -> payment provider -> payment.*
  notification     email / SMS summaries + alert.raised -> ops
  workflow-engine  commerce.* -> call jobs (scheduling interface), campaign.created -> call jobs, payment.failed -> mail,
                   call.finalized (no answer) -> redial job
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
| `scheduler` | Cloud Scheduler | 12 named cron jobs (recovery, dial/call reconciliation, stuck tools/notifications, DLQ alerts, retention, billing, event-stream trim/health); timer or `POST /jobs/{name}/run` |
| `task_queue` | Cloud Tasks | Redis sorted set of delayed "dial job X" commands, delivered to the dispatcher over HTTP with retries |
| `call_dispatcher` | Call Dispatcher | Eligibility (consent, calling hours in customer timezone, daily quota, concurrency), atomic claim, idempotent dial, reconciliation |
| `call_lifecycle` | Call Lifecycle Manager | Call state (the only writer of the status after `ringing`), conversation history, transfers, finalization |
| `post_call_processor` | Post-call processing (after Call Lifecycle) | On `call.finalized`: queues independent artifact and analysis events. Analysis plans notifications/callbacks and requests a shared `CrmProvider` update; late reports enrich without repeating follow-ups |
| `usage_metering` | Usage Metering | Voice + tool ledger, per-tenant rate card, never counts twice |
| `billing` | Billing + Payment provider | Invoices per tenant per month from rated usage only; charges via `PaymentProvider` |
| `notification_service` | Notification Module + Email/SMS provider | Email (SMTP -> Mailpit), SMS (Twilio adapter -> `sms-gateway-mock`), alerts |
| `audit_writer` | Audit Log Writer | Every event, PII masked, terminal consumer |
| `event_telemetry` | Observability (event telemetry) | Counts every event for Prometheus/alerts |
| `commerce_mock` | Commerce / CRM APIs | Fake store (orders, products, customers) + signed webhooks |
| `voice_simulator` | Vapi Voice Runtime | Fake Vapi: inbound/outbound calls, tool calls, transfers |
| `embedding_service` | Embeddings provider | OpenAI-compatible `/v1/embeddings` running all-MiniLM-L6-v2 (384 dims) |
| `sms_gateway_mock` | SMS provider | Twilio-compatible Messages API (local twin) |
| `context_agent/` (TypeScript) | - | Serverless Eve agent on Vercel: answers one question of a live call from our MCP tools (section 5a) |
| infra | Postgres+pgvector, Redis, SeaweedFS (S3), Jaeger, Prometheus, Alertmanager, Grafana | |

Swappable systems (interface `base.py` + `factory.py` + local implementation): voice, commerce, payment,
email, SMS, storage, task queue, event bus (Pub/Sub adapter optional), embeddings, context agent (Eve), call analyzer, shared CRM provider, structured LLM client.
The running stack uses the REAL adapters against local twins: Stripe -> `stripe-mock`, Twilio -> `sms-gateway-mock`,
SMTP -> Mailpit (inbox http://localhost:8025), OpenAI embeddings -> `embedding-service` (all-MiniLM-L6-v2),
S3 -> SeaweedFS. `docker compose --profile emulators up -d` adds the Pub/Sub and GCS emulators used by
`tests/integration/`.

## 3. Folder layout

```
shared/        config, database, events (envelope, outbox, bus, base consumer), scheduling (the
               application scheduling interface), task_queue, commerce, storage, embeddings,
               security (redaction, signatures, internal auth), telemetry, voice, tenancy, worker_runner
context_agent/     serverless Eve agent (TypeScript, own package.json and tests), deployed to Vercel
services/<name>/   one folder per service, split by feature (repository.py = SQL, service/handler = logic);
                   e.g. call_lifecycle (state + finalization) -> post_call_processor (artifacts, summary,
                   intent/resolution, CRM, notifications, callback)
db/migrations/     001 (original) ... 015 - every change is a NEW file (015 = call_reports + post-call columns)
infra/             prometheus (+alert rules), alertmanager, grafana, object-storage
scripts/           seed data (2 tenants) + end-to-end demo
tests/             unit tests + DB-backed tenant isolation test
docs/              CONTRACTS.md, ARCHITECTURE_REVIEW.md
```

## 4. Run it

Use Python 3.12 for the local virtual environment (matching the container).

```bash
cp .env.example .env                    # once
docker compose up -d --build            # 27 containers (+2 with --profile emulators); migrations run automatically
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python scripts/demo_call.py   # 2 tenants, 10 calls, transfer, campaign, commerce call, invoice
.venv/bin/python -m pytest tests -q     # tenant isolation test needs the stack running (else it skips)
```

If you manage Python with `uv`, the equivalent setup is `uv venv --python 3.12`
followed by `uv pip install --python .venv/bin/python -r requirements-dev.txt`.

For code changes, run the same checks as CI:

```bash
.venv/bin/python scripts/verify_repository.py --coverage
```

This runs lint, formatting, selected type checks, architectural boundaries,
compilation, and tests, with a measured coverage report. Skipped tests are shown
explicitly. CI uses `--unit-only --coverage`; it does not start Docker or the
optional emulators. See [verification scope](docs/CODEBASE_GUIDE.md#checks-that-keep-this-consistent).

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
docker compose logs -f call-lifecycle post-call-processor notification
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

### Manual Vapi test checklist

Prerequisites: complete §5 steps 1–4 above and activate an agent config for the
calling tenant. Use a real Vapi call; the simulator cannot verify speech or model
behavior. Keep the Vapi call log and `GET /api/calls/{id}` open for the same call.

1. **Steps 12 and 13 — speech/transcription:** call the tenant number and say a
   known sentence. Confirm that Vapi's transcript and our `call_messages` (the
   `messages` returned by `GET /api/calls/{id}`) contain that sentence.
2. **Step 14 — model/tool decision:** ask a question needing an enabled tool.
   Confirm a `tool-calls` webhook in the Vapi log and a `tool_invocations` row
   (`tool_invocations` in the call detail) containing its arguments and result.
3. **Step 15 — reply without a tool:** say a greeting or small-talk question.
   Confirm the spoken response and no new `tool_invocations` row for that turn.
4. **Step 24 — voice output:** listen to the reply and confirm it uses the
   configured voice, then inspect `assistant.voice.provider` / `voiceId` in Vapi.
5. **Switch providers:** these are agent-config fields, not the `VOICE_PROVIDER` /
   `LLM_PROVIDER` env var (dialer / post-call client). Send one
   `PUT /api/agent-configs/{id}` with a matching model and voice, for example:
   ```json
   {"llm_provider": "anthropic", "llm_model": "<an Anthropic model id listed by Vapi>", "voice_provider": "11labs", "voice_id": "<an ElevenLabs voice id>"}
   ```
   Activate with `POST /api/agent-configs/{id}/activate`, call again, and repeat
   the checks. In the Vapi call log confirm `assistant.model.provider` and
   `assistant.voice.provider` match the saved values. Add vendor credentials in
   Vapi's Integrations tab when required. Supported IDs are documented in the
   [model reference](https://docs.vapi.ai/providers/model/overview),
   [voice reference](https://docs.vapi.ai/providers/voice/overview), and
   [assistant API reference](https://docs.vapi.ai/api-reference/assistants/create).
6. **Failures:** a provider/model or provider/voice mismatch is accepted by our
   API. Inspect Vapi's call log error and the call's `ended_reason` / `status` in
   `GET /api/calls/{id}`; choose matching IDs and repeat the call.

## 5a. Policies, customer memory and the Eve context agent

The voice agent answers company questions only from the tenant's own data:

1. **At call start** the tenant's policies and the caller's latest memories are written into the system prompt,
   together with the rule to say "I do not have that information" when the answer is not there.
2. **During the call** the voice model can use six more tools: `get_company_context`, `search_policies`,
   `get_order_history`, `get_customer_memory`, `get_email_context` and `send_email`.
3. `get_company_context` asks the **Eve agent** in [`context_agent/`](context_agent/README.md). Eve calls our MCP server
   (`POST /mcp`), which offers the other five tools, and returns one short answer. If Eve is slow, down or switched off,
   the same tool returns the evidence it collected itself, so a call never depends on Eve.

After each call a PII-masked summary is stored as customer memory (Postgres + pgvector). Policies are knowledge articles
with `category: "policy"`; set it when creating an article, or later with `PATCH /api/knowledge-articles/{id}`.

| What | How |
|---|---|
| Without Eve (default) | `CONTEXT_AGENT_PROVIDER=disabled`; the tools and the prompt context still work |
| Eve in a local container | set `CONTEXT_AGENT_PROVIDER=eve` and a model key in `.env`, then `docker compose --profile eve up -d --build` |
| Eve on Vercel | follow [`context_agent/README.md`](context_agent/README.md), then set `CONTEXT_AGENT_URL`. Eve must reach `https://<your api>/mcp` |
| Inbound e-mail | your mail vendor (through a small adapter) sends signed JSON to `POST /webhooks/email` |
| Real e-mail, SMS, payments | `docker compose -f docker-compose.yml -f docker-compose.real-providers.yml up -d` |

What is serverless: the Eve agent runs on Vercel and scales to zero. The policy and memory store is ordinary Postgres, so a
serverless Postgres with pgvector 0.8 or newer works by changing `DATABASE_URL`. The Python API and workers are containers.

Security: every question carries two short-lived tokens. Eve verifies one; the other is valid only for this one call on
`/mcp`, and tenant and caller always come from it, never from the model. `MCP_TOKEN_SECRET` must never be given to Eve.

## 6. Production practices used

- **Transactional outbox** - DB change + event in one transaction; only the relay publishes; poison rows quarantined to the DLQ and replayable.
- **Multi-tenancy** - `tenant_id` on every table, event and query; tenant from API key hash, trusted phone-number/call mapping or provider-account mapping, never from caller data; isolation test.
- **Idempotency everywhere** - inbox dedupe, `processed_events`, unique usage/billing source keys, tool side-effect keys, call-job idempotency keys, dial idempotency keys, payment idempotency keys, one `call_reports` row per call, `calls.post_processed_at` (post-call work runs once), callback key `callback:<call_id>`, CRM key `crm:<call_id>`.
- **No duplicate dials** - job saved as `dialing` with an idempotency key before the provider call; `reconcile-dials` asks the provider before redialling.
- **Eligibility** - do-not-call/consent, calling hours in the customer's timezone, daily quotas, concurrency limits.
- **Live path** - synchronous tools, cached assistant config, tool authorization per tenant + agent config, `tool.requested` before and `tool.succeeded/failed` after; never waits for the bus.
- **Reliability** - at-least-once delivery, retries with back-off, DLQ + replay, stuck-tool sweep, missed-webhook reconciliation, task re-delivery safety net, advisory-locked cron jobs.
- **Security** - HMAC-signed provider webhooks, constant-time secret compares, internal token for service-to-service HTTP, hashed API keys, secrets + PII redacted in inbox/audit/logs, non-root containers.
- **Observability** - traces across every service (context travels in events and HTTP), Prometheus metrics in every service, 12 alert rules -> Alertmanager -> `alert.raised` -> notifications, Grafana dashboard, JSON logs with `trace_id`, health endpoints on every service.

## 7. Known limitations

See [the architecture review, section 6](docs/ARCHITECTURE_REVIEW.md#6-known-remaining-limitations) for the full L1–L22 list and follow-up scope.

- The secret guard covers API/workers outside local/test; local twins and migrate bypass it.
- Dead-letter replay republishes masked payloads; it cannot restore original PII.
- Late reports never change billing; late_report_duration_drift_seconds measures the difference. A previously failed call stays billed zero.
- Automatic httpx spans can expose ?phone= query parameters.
- The Anthropic adapter has not been run against the real API; prompt quality and real model compatibility remain unmeasured.
- An SMTP timeout leaves its sending thread running; a recorded failure may still arrive or arrive twice.
- A provider reporting active forever keeps the call open; restarting the simulator loses its in-memory call status.
- CRM lookup needs a local customer row; otherwise it returns found: false.
- Retention cannot discover old orphan objects; upload/delete races and permanently failing rows need operator attention.
- mask_pii_text misses formatted phones and names; llm with the fake client returns deterministic classifications.
- A slow dispatcher can dial after recovery has reset/failed its job; the separate dial give-up path also retains an unconditional failure event.
- The demo ages only its driven calls by AGE_MINUTES=180. REPORT_GRACE_MINUTES and max(60, MISSED_WEBHOOK_MINUTES) must be smaller; host Postgres must be reachable.

- The Eve agent has been tested with a scripted model only. Answer quality and response time with a real model are not measured, and it has not been deployed to Vercel.
- A frozen (not refused) Eve connection costs the caller up to `CONTEXT_AGENT_TIMEOUT_SECONDS` before the local evidence is used.
- Vapi payloads follow its published schema; no real Vapi call has been made with them.
- The sender of an inbound e-mail can be forged; the text is shown to the agent as information, never as proof of identity.

- Cloud adapters run against emulators and local mocks, not real cloud accounts (Pub/Sub, GCS, Stripe and OpenAI-compatible embeddings). Credentials, configuration and real provider behavior still need validation.
- The local embedding model is small: all-MiniLM-L6-v2, 384 dimensions.
- Twilio has no official mock; sms-gateway-mock is our own compatible endpoint.
- No SSO/OIDC or password reset flow; the dashboard is minimal.
- Event ordering is per stream, not per call; non-blocking retries can reorder events. Lifecycle status moves forward only.
- Grafana 11 logs one upstream “xychart already registered” line at start-up.
