# Workflow — 001-architecture-revamp

17 tasks in 3 waves. Inside a wave no task depends on another, and no two tasks edit the same source file (see
"File ownership"), so every task of a wave builds in its own worktree at the same time and merges in any order.
Shared hotspots (`docs/CONTRACTS.md`, `shared/config.py`, `shared/events/event_types.py`, `.env.example`) are append-only:
each task adds its own commented block, so a conflict there is resolved by keeping both sides.

## Tasks

### Wave 1 — foundations and independent fixes
- **T01 Config-first inbound** — app: api_service/webhooks · P: P1 · tier: deep · depends: — · spec: specs/01-config-first-inbound.md
  Loads the agent config through the cache before the call row is written and stores that config's id; proven by a test where a cached config differs from the DB default.
- **T02 Startup secret guard** — app: shared + api_service start-up · P: P10 · tier: deep · depends: — · spec: specs/02-startup-secret-guard.md
  Adds `app_env` and a guard that stops every worker and the API from starting with `change-me` secrets outside local; proven by start-up tests.
- **T03 Webhook keys and per-tenant tool ids** — app: api_service/webhooks/normalizer, tools, transfers + migration 016 · P: P13, P16 · tier: deep · depends: — · spec: specs/03-webhook-keys-and-tool-ids.md
  Fixes direction mapping and the timestamp-free dedupe key, and makes provider tool-call ids unique per tenant; proven by normalizer tests and a two-tenant same-id tool call.
- **T04 Consumer prepare step and masked dead letters** — app: shared/events, outbox_relay · P: P9, P11 (enables P6) · tier: deep · depends: — · spec: specs/04-consumer-prepare-and-masked-dead-letters.md
  Adds `prepare()` / `handle_prepared()` to `BaseEventConsumer` (I/O outside the transaction) and masks dead-letter envelopes; proven with a fake consumer and dead-letter rows.
- **T05 Missing report and forwarding reconcile** — app: call_dispatcher reconcile, call_lifecycle + migration 017 · P: P2, P3 · tier: deep · depends: — · spec: specs/05-missing-report-and-forwarding-reconcile.md
  Reconcile emits `call.report.missing` for ended calls and fails stuck `forwarding` calls; lifecycle finalizes from ended facts and accepts late reports (`call.report.enriched`); proven with lifecycle and SQL tests.
- **T06 CRM provider** — app: shared/crm · P: P7 · tier: standard · depends: — · spec: specs/06-crm-provider.md
  One `CrmProvider` (read + write) with memory, disabled and mock-HTTP implementations and a factory; proven against an in-process commerce-mock.
- **T07 LLM provider** — app: shared/llm · P: P8 · tier: deep · depends: — · spec: specs/07-llm-provider.md
  One `LlmClient.complete_json` with a deterministic fake and an Anthropic adapter behind `create_llm_client`; proven with an `httpx.MockTransport`.
- **T08 Agent config providers and simulator shape** — app: api_service/agent_configs, shared/voice/assistant_builder, voice_simulator/scenarios/base + migration 018 · P: P5, P14 · tier: standard · depends: — · spec: specs/08-agent-config-providers.md
  Stores `llm_provider` / `voice_provider` per config version, `build_assistant` reads them, a README manual Vapi checklist, and `find_first_article` reads `articles` only.

### Wave 2 — features built on wave 1
- **T09 Two-phase notification delivery** — app: notification_service, scheduler registry + migration 019 · P: P6 · tier: deep · depends: T04 · spec: specs/09-two-phase-notification-delivery.md
  Pending row committed, send in `prepare`-style outside any transaction, result in a second transaction, `sending` rows swept to `unknown` without resending.
- **T10 Provider status poll** — app: call_dispatcher voice_providers + reconciliation, voice_simulator routes · P: P4 · tier: deep · depends: T05 · spec: specs/10-provider-status-poll.md
  `VoiceProvider.get_call_status`, simulator `GET /calls/{id}`, and reconcile that asks the provider before failing or timing out a call.
- **T11 Post-call event split** — app: post_call_processor (all but analysis/) + migration 020 · P: P7, P9 · tier: deep · depends: T04, T06 · spec: specs/11-post-call-event-split.md
  `call.finalized` handler becomes DB-only; artifacts, analysis and CRM run as follow-up events with I/O in `prepare`; CRM write moves to `CrmProvider`.
- **T12 In-call CRM read tool** — app: api_service/tools, shared/voice/tool_catalog + migration 021 · P: P7 · tier: deep · depends: T06 · spec: specs/12-crm-read-tool.md
  New `lookup_crm_contact` tool through `CrmProvider`, tenant-scoped phone from the call row, permission seeded; proven through the tool gateway.
- **T13 Retention deletes stored objects** — app: scheduler retention job · P: P15 · tier: standard · depends: — · spec: specs/13-retention-object-cleanup.md
  Retention deletes the storage object before (or with) its `call_artifacts` row and keeps the row when the delete fails; proven with the local storage provider.

### Wave 3 — integration and proof
- **T14 LLM call analyzer** — app: post_call_processor/analysis · P: P8 · tier: deep · depends: T07, T11 · spec: specs/14-llm-call-analyzer.md
  `LlmCallAnalyzer` behind `call_analyzer_provider=llm`, falling back to keyword rules on any LLM error; proven with the fake LLM client.
- **T15 Late report enrichment** — app: post_call_processor consumer + new handler · P: P2 · tier: deep · depends: T05, T11 · spec: specs/15-late-report-enrichment.md
  Post-call consumes `call.report.enriched`: re-requests artifacts and fills an empty summary; never re-bills, never re-notifies.
- **T16 Stuck-job reset cap** — app: call_dispatcher recovery + migration 022 · P: P12 · tier: deep · depends: T10 (same `reconciliation.py`) · spec: specs/16-stuck-job-reset-cap.md
  Counts claimed → pending resets and fails the job with `call_job.failed will_retry=false` at `max_stuck_job_resets`.
- **T17 Live-path proof and docs** — app: scripts/demo_call.py, tests/integration, voice_simulator scenario, docs · P: P17 · tier: standard · depends: T01-T13 · spec: specs/17-live-path-proof-and-docs.md
  Demo + integration checks for the new paths; updates ARCHITECTURE_REVIEW.md, architecture_insights.html and README §7. Merges LAST in wave 3 (doc rows for T14-T16 are written from their specs and confirmed after they merge).

## Waves
- Wave 1: T01, T02, T03, T04, T05, T06, T07, T08 (parallel)
- Wave 2: T09, T10, T11, T12, T13 (parallel)
- Wave 3: T14, T15, T16, T17 (parallel; T17 merges last)

## File ownership (one owner per source file per wave)
- W1: T01 `api_service/webhooks/{handlers,call_resolver,live_lookup}.py` · T02 `shared/security/secret_guard.py`, `shared/worker_runner.py`, `api_service/main.py` · T03 `api_service/webhooks/normalizer.py`, `api_service/tools/repository.py`, `api_service/transfers/repository.py`, 016 · T04 `shared/events/base_consumer.py`, `outbox_relay/repository.py` · T05 `call_dispatcher/{call_repository,repository,reconciliation}.py`, `call_lifecycle/*`, 017 · T06 `shared/crm/*` · T07 `shared/llm/*` · T08 `api_service/agent_configs/*`, `shared/voice/assistant_builder.py`, `voice_simulator/scenarios/base.py`, README "Manual Vapi checklist" section, 018.
- W2: T09 `notification_service/*`, `scheduler/jobs/registry.py`, 019 · T10 `call_dispatcher/voice_providers/*`, `call_dispatcher/reconciliation.py`, `call_dispatcher/call_repository.py`, `voice_simulator/{routes,call_registry}.py` · T11 `post_call_processor/*` except `analysis/`, 020 · T12 `api_service/tools/{lookup_crm_contact,registry}.py`, `shared/voice/tool_catalog.py`, 021 · T13 `scheduler/jobs/retention_cleanup.py`, `scheduler/repository.py`, `scheduler/metrics.py` (must not edit `registry.py`). T12 also updates the snapshot in `tests/test_voice_tool_catalog.py`.
- W3: T14 `post_call_processor/analysis/*` · T15 `post_call_processor/{consumer,late_report,repository,metrics}.py`, `tests/test_post_call_repository.py` · T16 `call_dispatcher/{call_job_repository,repository,reconciliation}.py`, 022 · T17 `scripts/demo_call.py`, `scripts/seed_data.py` (enable `lookup_crm_contact` in demo configs), `docker-compose.yml` (`CRM_BASE_URL` for `api`, `LLM_PROVIDER`/`APP_ENV` passthrough), `tests/integration/test_revamp_live_paths.py`, `voice_simulator/scenarios/{crm_lookup,factory}.py`, `docs/ARCHITECTURE_REVIEW.md`, `docs/architecture_insights.html`, README §7, `tests/test_readme.py`, `tests/test_architecture_insights_data.py`, `shared/README.md`, stale comment/doc text in files no W3 task owns, in-place removal of `docs/CONTRACTS.md` lines superseded by appended blocks (e.g. old dedupe-key line ~189, message-type table ~178-182, `call_transfers`/assistant-request order notes).
- Append-only in every wave: `docs/CONTRACTS.md`, `shared/config.py`, `shared/events/event_types.py`, `.env.example`.

## Coverage
P1 → T01 · P2 → T05, T15 · P3 → T05 · P4 → T10 · P5 → T08 · P6 → T09 (T04) · P7 → T06, T11, T12 · P8 → T07, T14 · P9 → T04, T11 · P10 → T02 · P11 → T04 · P12 → T16 · P13 → T03 · P14 → T08 · P15 → T13 · P16 → T03 · P17 → T17

## Build graph
```mermaid
graph LR
  subgraph W1[Wave 1]
    T01; T02; T03; T04; T05; T06; T07; T08
  end
  subgraph W2[Wave 2]
    T09; T10; T11; T12; T13
  end
  subgraph W3[Wave 3]
    T14; T15; T16; T17
  end
  T04 --> T09
  T05 --> T10
  T04 --> T11
  T06 --> T11
  T06 --> T12
  T07 --> T14
  T11 --> T14
  T05 --> T15
  T11 --> T15
  T10 --> T16
  W1 --> T17
  W2 --> T17
```

## Worktrees
Branch `feat/001-architecture-revamp-NN` at `.claude/worktrees/001-architecture-revamp-NN`. Wave-1 worktrees base on
`feat/workflow-alignment`; a wave-2/3 worktree bases on the integration branch after the previous wave merged
(`/feature-worktree` reads `BASE:` in decisions.md; update it to the merged branch before starting the next wave).
