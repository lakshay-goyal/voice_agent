# Notes — T15 late report enrichment

Facts from `feat/workflow-alignment` @ e71dc9b plus the Contracts of specs 04, 05 and 11 (treated as base code).

## Producer (T05, spec 05)
- `call.report.enriched` is emitted by call-lifecycle as a follow-up of a late `call.report.received` (call already
  `finalized` or `failed`), once per `call_reports` row (API emits `call.report.received` only for a new report row,
  plus `processed_events`). Payload `{call_report_id, previous_status: "finalized"|"failed", summary_present, recording_present}`
  (spec 05 Contracts; flags describe the late report itself).
- Same transaction as the event: lifecycle copies the report onto the call filling only EMPTY columns (`started_at`,
  `ended_at`, `ended_reason`, `summary`, `transcript`, `recording_url`; never `duration_seconds`) and stores the
  conversation lines (spec 05 R11). So when T15 runs, the call row already holds whatever the report could fill.
- Billing: late report never changes billing (decisions.md; spec 05 R12 keeps `duration_seconds`). Usage is metered on
  `call.finalized` only (`services/usage_metering/consumer.py:80-131`); T15 must not emit `call.finalized`.
- Spec 05 Q2: `call.report.enriched` can arrive before the call's `call.finalized` (dispatcher-failed call whose
  `call.failed` is still pending) → T15 must accept it before post-processing.

## Why the summary is not empty when T15 runs
- `call_reports` UNIQUE `(tenant_id, call_id)` (`db/migrations/015_post_call_processing.sql:14-27`): a late report is the
  call's only report, so the first post-call run saw no provider summary, transcript, lines or recording
  (`call_messages` are written only from the report, `services/call_lifecycle/repository.py:157`).
- Post-call always writes a non-empty summary: `build_summary` never returns empty (`analysis/summary.py:57-79`) and
  `save_post_call_conclusions` sets `summary = COALESCE(NULLIF(summary, ''), $5)` (`repository.py:132-147`); T14 keeps
  "provider summary wins". So after post-processing, `calls.summary` is either the report summary (copied before the
  analysis ran) or a generated one; T05's fill-empty copy then skips it, and the provider summary never reaches the call row.
- `calls.summary` writers: lifecycle `save_call_report` (`call_lifecycle/repository.py:103-140`), T05 late copy
  (fill empty), post-call conclusions. Nothing else (grep of `summary` in dispatcher / webhooks).

## Post-call after T11 (spec 11 Contracts)
- Consumer `self.handlers` / `self.preparers` tables; `Handler(event, connection, prepared)`; events without a
  preparer get `None`, no I/O; T15 adds one handler entry + one interested type.
- `follow_ups.build_artifacts_requested_payload(recording_url, has_transcript)`, `needs_artifacts(...)`.
- Artifacts step reads the call from the DB in `prepare` (COALESCE calls.* / call_reports.*), skips an artifact whose
  row exists, so a repeated request is a no-op.
- Analysis `handle_prepared` locks the call and skips when `post_processed_at` is set; conclusions use
  `COALESCE(NULLIF(summary, ''), generated)`.
- `repository.call_has_messages`, `call_artifact_exists` (`repository.py:182-192`), `lock_finished_call` (`:14-52`).
- `handoff.py:67-77` `parse_uuid_or_none` (malformed ids must not reach SQL).
- Unknown / wrong-tenant call on post-call events → `ValueError` (retry, dead letter), spec 11 R3.

## Ownership
- workflow.md W3: T15 owns `post_call_processor/{consumer,late_report}.py` only; T14 owns `analysis/*`; no wave-3 task
  owns `post_call_processor/repository.py` or `metrics.py` (T16 = call_dispatcher, T17 = scripts/docs/compose).
- Append-only: `docs/CONTRACTS.md`, `shared/config.py`, `shared/events/event_types.py` (`CALL_REPORT_ENRICHED` already
  added by T05), `.env.example`.
- `.claude/CLAUDE.md` Layers: SQL lives in `repository.py`, metrics in `metrics.py`.

## Tests
- Postgres pattern of spec 11 (rolled-back outer transaction, `SavepointDatabase`, throwaway tenants, outbox read back).
- `processed_events` claim needs an existing tenant row (`shared/events/base_consumer.py:257-266`).
