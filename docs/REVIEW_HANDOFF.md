# Current contributor guidance

This handoff records the original implementation requirements and review.
For current file ownership, naming, examples, and verification commands, read
[CODEBASE_GUIDE.md](CODEBASE_GUIDE.md), [CONTRACTS.md](CONTRACTS.md), and the
owning service README. Historical check counts below describe their original
run; they are not results for the current checkout.

---

# Handoff: review the Voice Agent codebase against the architecture diagram, then fill every gap

You are taking over a Python voice-agent project. Your job has two parts:

1. **Review.** Compare the codebase, component by component, with the architecture diagram, and review its quality.
2. **Complete.** Implement every component, event and rule in the diagram that is missing or only partly done, so that the system matches the architecture with nothing left out. Keep the code production-ready and easy for a beginner to read.

Work in `/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent`.

---

## 1. Background

- **What it is.** An AI customer-support call center. A voice agent calls customers (outbound) and answers their calls (inbound). During a call it uses tools (knowledge search, tickets, callbacks, human handoff) to solve the customer's problem. Every call, every line of conversation, every tool use and every event is saved.
- **The source of truth** is the architecture diagram `Untitled-2026-09-14-2344.excalidraw.svg` in the repo root. Its title is "AI Commerce Agent Platform — Event-driven HLD" (Vapi + Google Cloud, multi-tenant). The SVG is large, so pull its text labels out with a script instead of reading the raw file:
  ```bash
  python3 -c "import re,html;s=open('Untitled-2026-09-14-2344.excalidraw.svg').read();print('\n'.join(html.unescape(x) for x in re.findall(r'<text[^>]*>(.*?)</text>',s,re.S)))"
  ```
  The diagram has three lanes:
  - **01 Call initiation & live requests**
  - **02 Capture every material call, tool & business event**
  - **03 Event subscribers (independent consumer transactions)**

  Its notes add rules for these areas: EVENT CONTRACT, SCHEDULING, LIVE, RELIABILITY and OPERATIONS. Read every note, because each one is a requirement.
- **The first version was deliberately cut down.** It was built in one hour and left out CRM/commerce, billing, payments, multi-tenancy, Cloud Tasks and Cloud Storage. **The owner now wants the full architecture.** Do not leave out any component or service that the diagram shows.
- **How the current code works:**
  - Eight services live in `services/`, and shared code lives in `shared/`.
  - Data is stored in Postgres 16, running in Docker.
  - Events flow through a transactional outbox in Postgres. The `outbox_relay` service publishes them to Redis Streams, where consumer groups pick them up.
  - Telemetry is OpenTelemetry, sending traces to Jaeger and metrics to Prometheus.
  - `voice_simulator` acts as a fake Vapi.
- **Read these first:**
  - `README.md`. Section 7 lists known limitations.
  - `docs/CONTRACTS.md`: event payloads, webhook formats and endpoints.
  - `db/migrations/001_initial_schema.sql`
  - `shared/events/base_consumer.py`
  - `shared/events/outbox.py`
  - `shared/worker_runner.py`

## 2. Current state compared with the diagram (starting point — check every row yourself)

| Diagram component | Current state | What is missing |
|---|---|---|
| Business dashboard / Campaigns / tenant admin (Admin API) | Admin REST API only (`services/api_service`) | Tenants, campaigns (bulk outbound with schedule and audience), a simple dashboard UI |
| Cloud Scheduler (cron / recovery) | Recovery loop inside `call_dispatcher/recovery.py` | Its own scheduler service that runs named cron jobs (recovery, reconciliation, retention cleanup, DLQ alerts) and triggers them over scheduled HTTP or commands |
| Cloud Tasks (delayed outbound commands) | Missing. The dispatcher polls the `call_jobs` table | A delayed-command queue (for example a Redis sorted set or stream behind a `TaskQueue` interface and factory) that delivers "dial job X" commands to the dispatcher at the right time |
| Call Dispatcher (eligibility / atomic claim) | Atomic claim (`FOR UPDATE SKIP LOCKED`), retries | Eligibility checks: consent / do-not-call, calling hours by customer timezone, per-tenant quotas and concurrency limits; protection against dialing the same job twice |
| Customer phone / Vapi Voice Runtime | `VoiceProvider` factory (simulator, Vapi) | Full support for inbound and outbound, assistant + telephony settings for each tenant |
| Human support (approved destination, Transfer) | `transfer_to_human` only emits an event | A real transfer to an approved, configured destination (Vapi transfer / `transfer-destination-request`), with records of the transfer and its report |
| Agent Configuration (prompts / tools / voice) | `agent_configs` table and API | Config for each tenant, versioning, `config.*` events, fast cached loading on the live path |
| Application API (tenant auth / Vapi ingress) | Admin key + webhook secret | Tenant authentication (API key or JWT for each tenant), tenant resolved from the trusted number/call mapping, request-type classification exactly as the diagram's diamond shows |
| Secure Tool Gateway (RAG / commerce / actions, authorize + execute) | Six tools; `tool.requested/succeeded/failed` are recorded | Per-tenant, per-tool **authorization** before execution; idempotency for side effects; commerce tools (order lookup, product info, customer lookup); RAG on **pgvector** scoped to the tenant (today it uses Postgres full-text search) |
| Commerce / CRM APIs (orders / products / customers) | Missing | A `CommerceProvider` interface with a mock/local implementation (and a place to plug a real one in), commerce webhooks coming into the Application API, `commerce.*` events |
| Cloud Storage (knowledge / call artifacts) | Missing (only `recording_url` is stored) | A `StorageProvider` interface and factory (local filesystem or a MinIO container; GCS as an optional adapter). Application code uploads and downloads files; the database stores only references |
| Webhook / Event Normalizer (verify, map tenant, correlate, dedupe / redact) | Verify, correlate, dedupe and redact are done | Tenant mapping. The **call / tool / business envelope** types as separate normalizers |
| PostgreSQL + pgvector (inbox/outbox, audit, calls, usage, billing) | Postgres with no pgvector | Switch to the `pgvector/pgvector` image, add embeddings for knowledge, billing tables, `tenant_id` on every table, retention controls |
| Event Processing (outbox relay / workflow handlers, retries / reconciliation) | Outbox relay only | **Workflow handlers**, for example: turn commerce events (such as order delayed or refund requested) into call jobs through the scheduling interface; reconciliation of missed webhooks and of uncertain dial results |
| Cloud Pub/Sub (domain events / subscriptions, dead-letter routing) | Redis Streams, consumer groups, DLQ table + stream, replay endpoint | Check that it matches the diagram; keep it behind the `EventBus` interface (a Pub/Sub adapter is optional) |
| Audit Log Writer | Done, with PII masking | Retention policy; confirm it is a terminal consumer that emits no events |
| Call Lifecycle Manager | Done | Check all of `call.received/started/ended/failed`, transfer, and the report path |
| Usage Metering (voice + tool usage ledger) | Done | Usage per tenant; never count a call twice; a rate card |
| **Billing (rated usage / invoices)** | **Missing** | A billing consumer: consumes **only** `usage.recorded`, builds invoices per tenant per period, sends payments through the provider, emits `payment.*` events |
| **Payment provider (TBD)** | **Missing** | A `PaymentProvider` interface, a fake implementation and a factory |
| Notification Module (summaries / alerts) + Email/SMS provider (TBD) | Console + SMTP email; SMS only prints to the console | An SMS sender interface with a fake implementation; alerts (failed calls, DLQ growth, quota exceeded) |
| Observability (logs / traces / alerts) | JSON logs, traces across all services, Prometheus metrics | **Alerting rules** (Prometheus rules or Alertmanager), a Grafana dashboard, event metrics consumed by observability; operational telemetry kept separate from the audit ledger |
| Event contract | `event_id, call_id, tool_invocation_id, correlation_id, causation_id, event_type, occurred_at, schema_version` | **`tenant_id`** is missing. Add it everywhere and handle schema-version upgrades |
| Event types | call.*, call_job.*, tool.*, call.finalized, notification.*, usage.recorded | `commerce.*`, `payment.*`, `config.*`, `call.transfer` / report, invoice events |
| RELIABILITY note | At-least-once delivery, idempotent inbox/outbox, retry/DLQ/replay | Consent enforcement, quotas, tenant scope, reconciliation of uncertain dial outcomes (`docs/REFERENCE.md` §7) |

Treat this table as a starting point, not the final answer. Find anything else the diagram shows that the table misses.

## 3. What you must do

### Part A: Review first (write it down before changing code)

Create `docs/ARCHITECTURE_REVIEW.md` with:
- **A traceability matrix** with one row for every box, ellipse, diamond, arrow label and note in the SVG. Columns: implemented / partial / missing, plus the file paths that implement it.
- **Code-quality findings**, each with `file:line`, severity, the concrete failure scenario and the fix. Cover:
  - correctness
  - transaction boundaries (is each event saved in the same transaction as its business change?)
  - idempotency
  - race conditions
  - security: authentication, tenant isolation, secret handling, PII
  - observability gaps
  - SOLID violations
  - places that need a factory or interface but do not have one
  - code that is too clever for a beginner to follow
- **A gap plan:** the ordered list of what you will build.

### Part B: Build every missing piece

Follow the patterns that already exist. Do not invent a second way of doing the same thing.

1. **New services** each get their own folder in `services/<name>/` with `main.py`, feature subfolders, `repository.py` (SQL only), service/handler classes (the logic) and `metrics.py`. Add each one to `docker-compose.yml` with a metrics port, and add it to `infra/prometheus/prometheus.yml`. The diagram needs at least these:
   - scheduler (Cloud Scheduler)
   - task queue / command delivery (Cloud Tasks)
   - event processing / workflow handlers
   - billing
   - mock commerce provider
   - storage (MinIO or local)
   - Alertmanager/Grafana configuration
2. **Database changes** go only in **new** migration files (`db/migrations/002_*.sql`, `003_*.sql`, …). Never edit `001`.
3. **Events and state together.**
   - Every business change and its event are saved in **one transaction** through `save_event_to_outbox`.
   - Only `outbox_relay` publishes events.
   - Every consumer subclasses `BaseEventConsumer`.
   - Every new event and payload is documented in `docs/CONTRACTS.md` first.
4. **Swappable external systems** sit behind an abstract interface with a `create_*` factory that reads `Settings`, and each has a working fake or local implementation so `docker compose up` runs with no accounts:
   - voice
   - commerce
   - payment
   - SMS/email
   - storage
   - task queue
   - event bus
   - embeddings
5. **Multi-tenancy:**
   - `tenant_id` on every table, event and query.
   - Tenant resolved from the trusted phone number or call mapping, never from data the caller sends.
   - A test proving that one tenant cannot read another tenant's data.
6. **Live path rules (from the diagram):**
   - Tool requests are synchronous.
   - Never wait for Pub/Sub, billing or notification delivery.
   - Load the assistant config quickly (cache it).
   - Return the tool result directly to Vapi.
   - Record `tool.requested` before execution and `tool.succeeded/failed` after it.
7. **Billing rules (from the diagram):**
   - Billing consumes **only** rated `usage.recorded` events.
   - Never count a call twice.
   - Invoice and payment status are stored in the same Postgres database.
8. **Fix the known limitations in `docs/REFERENCE.md` §7:**
   - duplicate-dial risk
   - tool rows stuck in `requested`
   - poison outbox rows

## 4. Code-style rules (mandatory)

- **Write for a beginner.** Write the code the way a first-year student's very clean first project would look:
  - plain functions and small classes
  - descriptive names (no `cfg`, `res`, `fn`)
  - a short docstring on every module and class explaining **why** it exists
  - comments that explain the reasoning, not the syntax
  - no metaprogramming, no clever one-liners, no deep inheritance
- **SOLID:**
  - Routes stay thin.
  - Repositories only run SQL.
  - Services and handlers hold the logic.
  - Interfaces live in `base.py`; implementations depend on abstractions.
- **Factories** (`factory.py` with `create_<thing>(settings)`) for every swappable dependency.
- **Folders by feature**, not by technical layer.
- **Production practices:**
  - type hints
  - Pydantic validation at every boundary
  - structured logs with `extra={...}` and never a secret in a log
  - OpenTelemetry spans around important work
  - Prometheus metrics for every new service
  - health endpoints
  - graceful shutdown (handled by `run_worker`)
  - non-root containers
  - retries with back-off, DLQ, idempotency keys

## 5. Constraints

- Python 3.12 inside Docker.
- PostgreSQL in Docker (use the `pgvector/pgvector:pg16` image).
- Redis Streams for events.
- No paid accounts are needed to run locally. Google Cloud parts get local equivalents behind interfaces; GCP adapters are optional extras.
- Do not break what already works: `scripts/demo_call.py` must still pass.
- Do not delete data volumes or run destructive commands unless they are needed. If you must reset the database, use `docker compose down -v` on **this project only**.
- Other unrelated Docker containers run on this machine. Do not touch them, and check that a port is free before you use it.
- If the work is big, split it across parallel subagents by service. Give each one a narrow scope and point it at `docs/CONTRACTS.md` so they integrate cleanly.

## 6. Definition of done

- [ ] `docs/ARCHITECTURE_REVIEW.md` exists, and every row in its traceability matrix is **implemented**. Anything intentionally simplified is explained.
- [ ] `docker compose up -d --build` starts every service and all are healthy, with all migrations applied.
- [ ] `.venv/bin/python scripts/demo_call.py` passes. Extend it to also cover:
  - a campaign
  - a commerce-event-triggered call
  - a transfer to a human
  - billing producing an invoice
  - two tenants
- [ ] `.venv/bin/python -m pytest tests -q` passes, with new unit tests for every new pure-logic module and a tenant-isolation test.
- [ ] One trace in Jaeger (http://localhost:16686) covers the call across all services. Every service shows `up` in Prometheus (http://localhost:9090), and alert rules are loaded.
- [ ] Zero `ERROR` lines or tracebacks in `docker compose logs` after the demo.
- [ ] `docs/CONTRACTS.md` and `README.md` are updated: service table, diagram, how to run, and the remaining known limitations.

Final report (short): what was missing, what you built (files for each component), verification output, and anything still not done, with the reason.
