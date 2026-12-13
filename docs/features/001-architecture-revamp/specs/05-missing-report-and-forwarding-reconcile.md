# Spec 05 — Missing report and forwarding reconcile

Feature: 001-architecture-revamp · Task: T05 · Tier: deep · P: P2, P3 · Depends: —

## Problem
A call that hangs up but never gets its end-of-call report is failed by the dispatcher
(`services/call_dispatcher/call_repository.py:63-64`, branch "ended > missed_webhook_minutes"), and a report that
arrives after the call is final is thrown away (`services/call_lifecycle/consumer.py:151-153`) — gap G3. Calls stuck in
`forwarding` match no reconcile branch and stay open forever (`call_repository.py:53-65`) — gap G4. When this task is
done the dispatcher marks an `ended` call without a report once (`calls.report_missing_at`) and emits
`call.report.missing` without touching its status; the lifecycle finalizes it from the `call.ended` facts; a late
report is saved onto the final call (empty fields only), never re-finalized or re-billed, and announced once with
`call.report.enriched`; stuck `forwarding` calls are failed like `in_progress` ones.

## Requirements
- **R1** (P3) When `fail_calls_missing_webhooks` runs, the dispatcher shall treat a `forwarding` call exactly like an
  `in_progress` call: no `call.ended` marker and `updated_at` older than `in_progress_minutes` → status `failed`,
  `ended_reason = 'missed_webhook_timeout'`, returned so `reconcile_calls` emits `call.failed`.
- **R2** (P2) The `fail_calls_missing_webhooks` query shall never select a call whose status is `ended`, so the
  dispatcher never writes the status of a call that hung up.
- **R3** (P2) When `mark_reports_missing(connection, grace_minutes, limit)` runs, the dispatcher shall, for at most
  `limit` calls with status `ended`, `report_missing_at IS NULL`, `updated_at` older than `grace_minutes` and no
  `call_reports` row of the same tenant and call, set `report_missing_at = now()` (status and `updated_at` unchanged)
  and return `id, tenant_id, call_job_id, started_at, ended_at, ended_reason` of each.
- **R4** (P2) When `reconcile_calls` runs, the dispatcher shall, in the same transaction as the R1 failures, call
  `mark_reports_missing` with `settings.report_grace_minutes` and save one `call.report.missing` event per returned call
  (payload in Contracts, `correlation_id = call_id`), count each with metric `REPAIRS{job="reconcile_calls",
  action="report_missing"}`, and return the number of failed calls plus the number of reports marked missing.
- **R5** (P2) If a call already has `report_missing_at` set, then `reconcile_calls` shall not emit `call.report.missing`
  for it again.
- **R6** (P2) The call-lifecycle consumer shall subscribe to `call.report.missing` and dispatch it through its
  `self.handlers` table to `handle_call_report_missing`.
- **R7** (P2) When `call.report.missing` arrives for a call of the event's tenant whose locked row has status `ended` and
  no `call_reports` row, the call lifecycle shall set `duration_seconds` (only if NULL) to
  `duration_from_ended_facts(started_at, ended_at)`, re-read the row with `lock_call`, decide the outcome with
  `decide_call_outcome(row.ended_reason, row.duration_seconds)`, and finalize that re-read row through
  `CallFinalizer.finalize` (job marked completed), emitting exactly one `call.finalized` whose `duration_seconds` is the
  row's value.
- **R8** (P2) If `call.report.missing` arrives but the call already has a `call_reports` row (the report landed after the
  dispatcher marked it), then the call lifecycle shall change nothing and emit nothing; the pending
  `call.report.received` finalizes the call (report wins).
- **R9** (P2) If `call.report.missing` arrives for a call whose status is not `ended` (already `finalized` / `failed`, or
  any earlier status), then the call lifecycle shall change nothing and emit nothing.
- **R10** (P2) If `call.report.missing` names a call that does not exist for the event's tenant (wrong tenant or deleted),
  then the call lifecycle shall log a warning and return without writing or emitting (the event is acknowledged).
- **R11** (P2) When `call.report.received` arrives for a call of the event's tenant whose status is `finalized` or
  `failed`, the call lifecycle shall copy the report onto the call filling only empty columns (`started_at`, `ended_at`,
  `ended_reason`, `summary`, `transcript`, `recording_url`; never `duration_seconds`), store the conversation lines,
  leave the status unchanged, emit no `call.finalized`, and emit exactly one `call.report.enriched` (payload in Contracts).
- **R12** (P2) When a late report carries a `duration_seconds`, the call lifecycle shall observe
  `duration_drift_seconds(stored, reported)` (stored NULL counts as 0, the billed value; equal durations observe 0) on
  histogram `late_report_duration_drift_seconds`, and keep the stored (billed) `duration_seconds` unchanged.
- **R13** (P2) While a call's status is earlier than `finalized` / `failed`, the call lifecycle shall finalize it from
  `call.report.received` exactly as today (report values, `decide_call_outcome`, one `call.finalized`).
- **R14** (P2) When the same `call.report.missing` or late `call.report.received` event is delivered twice, the call
  lifecycle shall produce the effects once (one `call.finalized` or one `call.report.enriched`) via `processed_events`.
- **R15** (P2) The `can_move_to` and `should_finalize` functions shall stay unchanged (no edit); their current results
  already give `should_finalize(status, "call.report.missing")` = `True` only for statuses other than
  `finalized` / `failed`.
- **R16** (P2) If `call.report.received` names no call of the event's tenant (wrong tenant or unknown call), then the
  call lifecycle shall raise `ValueError` as today (retry, then dead letter) and write nothing.

## Decisions
- The dispatcher never finalizes or changes the status of an `ended` call; it only writes the marker and emits the event
  — source: decisions.md "Lifecycle stays the only writer of final call status"; CONTRACTS.md:133.
- Outcome from ended facts uses `decide_call_outcome(ended_reason, duration)`, not a forced `completed` (prd.md:21-24
  says `completed`) — source: decisions.md "A call finalized from `call.ended` facts gets outcome from
  `decide_call_outcome`"; `call_lifecycle/outcome.py:33-52`.
- Duration from ended facts = `round((ended_at - started_at).total_seconds())`, clamped at 0; `started_at` NULL (the
  call never reached `in_progress`) → 0, which `decide_call_outcome` turns into `failed` — source: outcome.py:50-51,
  CONTRACTS.md:114 "duration_seconds == 0 -> failed".
- The lifecycle uses its locked `calls` row for `started_at`, `ended_at`, `ended_reason`; the event payload is a
  snapshot for consumers and audit only — source: `lock_call` pattern `call_lifecycle/repository.py:24-37`.
- `report_grace_minutes` (default 10) replaces `missed_webhook_minutes` for `ended` calls; "ended since" is measured
  on `calls.updated_at` (set by `mark_call_ended`, `repository.py:87-94`), the same clock the old branch used, and
  `mark_reports_missing` does not touch `updated_at` — source: contracts.md Settings; `call_repository.py:63-64`.
- Once-per-call for `call.report.missing` is the `report_missing_at IS NULL` guard in the same UPDATE that sets it,
  inside the transaction that saves the event — source: contracts.md DB row 017.
- A forwarded call uses the existing `call.failed` reason `missed_webhook_timeout` and the 60-minute live timeout
  (`IN_PROGRESS_TIMEOUT_MINUTES`, `reconciliation.py:35`) — source: P3 "reconciled like `in_progress`".
- Late report = status `finalized` or `failed` at the time the lifecycle locks the row; a new pure helper
  `is_late_report` states it instead of reusing `should_finalize`, so the finalize guard stays as it is — source: P2,
  `outcome.py:55-68`.
- Late report columns are filled with `COALESCE(existing, report)`, but `duration_seconds` is never filled: it is the
  billed value (or NULL = billed 0, `services/usage_metering/consumer.py:81-85`), and billing keeps the duration of the
  first `call.finalized` (`voice:<call_id>`, `consumer.py:124-131`) because no second `call.finalized` is emitted; the
  report's own duration stays in `call_reports` and its difference is observed as drift — source: decisions.md "Late
  report never changes billing"; OPEN late-report drift default.
- The finalize-from-facts handler re-reads the row after writing the duration, because `CallFinalizer.finalize` takes
  `duration_seconds` from the record it is given (`finalizer.py:78`); the report path does the same
  (`consumer.py:173-174`).
- Only the histogram named in decisions.md is added; no extra late-report counter — source: decisions.md OPEN drift
  default.
- The migration 017 index is created exactly as contracts.md fixes it (`(tenant_id, status, updated_at)`), see Q5.
- `call.report.enriched` once per `call_reports` row is guaranteed by the API emitting `call.report.received` only for a
  newly inserted report (`webhooks/call_envelope.py:233-255`) plus `processed_events` for redelivery — source:
  contracts.md event table.
- `summary_present` / `recording_present` describe the late report itself (non-empty `summary` / `recording_url` in the
  payload), so T15 knows what new material arrived — source: contracts.md payload; T15 row in workflow.md.
- A late report for an unknown call keeps today's behaviour (raise → retry → dead letter, `consumer.py:148-150`); an
  unknown call on `call.report.missing` is only logged, like `call.failed` (`consumer.py:183-188`), because the
  dispatcher read that row a moment ago and a retry cannot fix it — source: existing handlers.
- New pure helpers live in a new module `services/call_lifecycle/report_timeout.py` (one test file per module) —
  source: CODEBASE_GUIDE "small pure-logic modules"; `.claude/rules/tests.md`.
- `reconcile_calls` keeps returning one `int` (the route `routes.py:71-73` is not owned) — source: workflow.md File
  ownership W1.

## Contracts
Migration `db/migrations/017_report_timeouts.sql` (new; writer `call_dispatcher/call_repository.py`, readers
`call_dispatcher/call_repository.py`):
```sql
-- 017: report timeouts (001-architecture-revamp T05)
--   report_missing_at: set once by call-dispatcher reconcile_calls when an 'ended' call has no
--   end-of-call report after REPORT_GRACE_MINUTES; it emits call.report.missing in the same transaction.
ALTER TABLE calls ADD COLUMN IF NOT EXISTS report_missing_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_calls_reconcile_open_calls
    ON calls (tenant_id, status, updated_at)
    WHERE status IN ('ended', 'forwarding');
```
Dispatcher SQL (`services/call_dispatcher/call_repository.py`; facade method of the same name in `repository.py`):
```python
async def mark_reports_missing(connection, grace_minutes: int, limit: int) -> list[dict]
# UPDATE calls SET report_missing_at = now()
# WHERE id IN (SELECT calls.id FROM calls
#              WHERE calls.status = 'ended' AND calls.report_missing_at IS NULL
#                AND calls.updated_at < now() - make_interval(mins => $1)
#                AND NOT EXISTS (SELECT 1 FROM call_reports
#                                WHERE call_reports.tenant_id = calls.tenant_id AND call_reports.call_id = calls.id)
#              LIMIT $2 FOR UPDATE OF calls SKIP LOCKED)
# RETURNING id, tenant_id, call_job_id, started_at, ended_at, ended_reason
#
# fail_calls_missing_webhooks: branch B status list becomes ('queued','ringing','in_progress','forwarding');
# branch C (calls.status = 'ended') is removed; everything else unchanged.
```
Event `call.report.missing` (producer call-dispatcher `reconcile_calls`, consumer call-lifecycle):
```python
DomainEvent(event_type="call.report.missing", source_service=<dispatcher service_name>,
            tenant_id=str(call.tenant_id), call_id=str(call.id), correlation_id=str(call.id),
            payload={"reason": "report_timeout",
                     "ended_at": "<ISO 8601>" | None, "started_at": "<ISO 8601>" | None,
                     "ended_reason": str | None, "call_job_id": "<uuid>" | None})
```
Event `call.report.enriched` (producer call-lifecycle, `event.create_follow_up` of the `call.report.received`;
consumer post-call-processor in T15):
```python
payload={"call_report_id": "<uuid from the call.report.received payload>",
         "previous_status": "finalized" | "failed",       # status at the time of the late report (unchanged)
         "summary_present": bool,                          # report summary non-empty
         "recording_present": bool}                        # report recording_url non-empty
```
Lifecycle pure helpers (`services/call_lifecycle/report_timeout.py`, new; caller `call_lifecycle/consumer.py`):
```python
def duration_from_ended_facts(started_at: datetime | None, ended_at: datetime | None) -> int  # >= 0; None -> 0
def may_finalize_from_ended_facts(call_status: str, has_report: bool) -> bool  # status == "ended" and not has_report
def is_late_report(call_status: str) -> bool                                   # status in {"finalized", "failed"}
def build_report_enriched_payload(call_report_id: str, previous_status: str, report_payload: dict) -> dict
def duration_drift_seconds(stored: int | None, reported: int | None) -> int | None
    # abs(reported - (stored or 0)); None when reported is None
```
Lifecycle SQL (`services/call_lifecycle/repository.py`, all `tenant_id` first and in every WHERE):
```python
async def has_call_report(connection, tenant_id, call_id) -> bool
async def set_duration_if_missing(connection, tenant_id, call_id, duration_seconds: int) -> None
    # UPDATE calls SET duration_seconds = COALESCE(duration_seconds, $3), updated_at = now() WHERE tenant_id=$1 AND id=$2
async def enrich_call_from_late_report(connection, tenant_id, call_id, started_at, ended_at,
                                       ended_reason, summary, transcript, recording_url) -> None
    # every listed column = COALESCE(column, $n) (text: COALESCE(NULLIF(column, ''), $n)); duration_seconds and
    # status untouched; updated_at = now()
```
Metrics (`services/call_lifecycle/metrics.py`):
```python
LATE_REPORT_DURATION_DRIFT_SECONDS = Histogram("late_report_duration_drift_seconds",
    "Absolute difference between a late report's duration and the billed duration")
```
Settings (`shared/config.py`, appended block) and `.env.example`:
```python
# --- report timeouts (001-architecture-revamp T05) ---
# An 'ended' call without its end-of-call report for this long -> call.report.missing (lifecycle finalizes it)
report_grace_minutes: int = 10
```
`EventType` (`shared/events/event_types.py`, appended commented block at the end of the class):
`CALL_REPORT_MISSING = "call.report.missing"`, `CALL_REPORT_ENRICHED = "call.report.enriched"`.

## Changes
1. `docs/CONTRACTS.md` — append row `| 017_report_timeouts.sql | call-dispatcher (001 T05) | calls.report_missing_at + partial index (tenant_id, status, updated_at) WHERE status IN ('ended','forwarding') |` to "Migrations"; append rows for `call.report.missing` and `call.report.enriched` at the end of the "Domain events" table; append a row `| call-lifecycle (001 T05 addition) | also `call.report.missing`; also emits `call.report.enriched` |` at the end of "Who consumes what"; append section "Report timeouts and late reports (001-architecture-revamp T05)" with `report_grace_minutes`, the `forwarding` reconcile rule, the late-report rule, and the sentences it supersedes (`docs/CONTRACTS.md:122` "emits only `call.finalized`", `:135` "fails ended calls without a report", `:240` `reconcile_calls` row "or `ended` without a report").
2. `db/migrations/017_report_timeouts.sql` (new) — as in Contracts, modelled on `db/migrations/015_post_call_processing.sql`.
3. `shared/config.py` — append the `report_grace_minutes` block.
4. `.env.example` — append `# Report timeouts (T05)` + `REPORT_GRACE_MINUTES=10`.
5. `shared/events/event_types.py` — append the commented T05 block with the two constants.
6. `services/call_dispatcher/call_repository.py` — branch B gains `forwarding`, branch C removed, docstring updated;
   new `mark_reports_missing` per Contracts.
7. `services/call_dispatcher/repository.py` — facade method `mark_reports_missing(connection, grace_minutes, limit)`.
8. `services/call_dispatcher/reconciliation.py` — `reconcile_calls` calls `mark_reports_missing` in the same transaction,
   emits `call.report.missing`, counts `REPAIRS{reconcile_calls, report_missing}`, returns the sum; constant
   `REPORT_TIMEOUT_REASON = "report_timeout"`; module and method docstrings updated (item 3).
9. `services/call_lifecycle/report_timeout.py` (new) — pure helpers per Contracts.
10. `services/call_lifecycle/repository.py` — `has_call_report`, `set_duration_if_missing`, `enrich_call_from_late_report`.
11. `services/call_lifecycle/metrics.py` — the `late_report_duration_drift_seconds` histogram.
12. `services/call_lifecycle/consumer.py` — interested type + handler entry for `call.report.missing`;
    `handle_call_report_missing` (R7-R10); `handle_call_report_received` branches to a private
    `_enrich_from_late_report` when `is_late_report(status)` (R11, R12), otherwise unchanged (R13); module docstring.
13. `services/call_lifecycle/README.md` — the two new paths (missing report, late report) and the new event.
14. `tests/test_report_timeout.py` (new) — TP01-TP06, pure, no Docker.
15. `tests/test_call_repository.py` (new) — TP07-TP12, Postgres (skips when unreachable; each test inside a transaction
    that is rolled back, calls the SQL with `limit=100000` so stale dev rows cannot crowd out the test's rows, and
    asserts only on rows it inserted).
16. `tests/test_dispatch_reconciliation.py` (new) — TP13-TP15, fakes, no Docker.
17. `tests/test_call_lifecycle_consumer.py` (new) — TP16-TP28, Postgres (skips when unreachable; consumer transactions run
    as savepoints inside an outer transaction that is rolled back).

## Edge cases
- **E1** Report arrives between the dispatcher marking the call and the lifecycle reading `call.report.missing` →
  report wins, missing event is a no-op (R8).
- **E2** Lifecycle handles `call.report.missing` first, report arrives later → late-report enrichment, no second
  `call.finalized`, no second bill (R7, R11).
- **E3** `started_at` NULL (call ended from `ringing`) → duration 0 → outcome `failed`, `call.finalized` duration 0
  (usage metering skips 0) (R7).
- **E4** Clock skew `ended_at < started_at` → duration 0 (R7).
- **E5** Hang-up reason `customer-did-not-answer` / `assistant-forwarded-call` → `failed` / `transferred` via the rule (R7).
- **E6** Same `call.report.missing` delivered twice, or the dispatcher run twice → one event, one finalize (R5, R14).
- **E7** Wrong tenant on `call.report.missing` → no write, acknowledged (R10); wrong tenant on a late report → today's
  raise / retry / dead-letter (R16).
- **E8** Late report for a call failed by the dispatcher (whether or not its `call.failed` was processed yet) →
  enrichment runs (`previous_status: failed`), `duration_seconds` stays NULL, drift observed against 0; the later
  `call.finalized (failed)` carries 0 as today — see Q2 (R11, R12).
- **E14** `call.report.missing` keeps failing in the lifecycle and is dead-lettered → the call stays `ended` with
  `report_missing_at` set; recovery is dead-letter replay — see Q6 (R5).
- **E9** Late report whose summary is empty and recording missing → `summary_present: false`,
  `recording_present: false`, columns stay as they were (R11).
- **E10** Late report duration 120 s vs billed 95 s → drift 25 observed, `duration_seconds` stays 95 (R12).
- **E11** `forwarding` call with a `call.ended` marker but status not yet `ended` → not failed (lifecycle is behind) (R1).
- **E12** `forwarding` call updated 30 min ago → untouched (R1).
- **E13** Concurrent reconcile runs → `FOR UPDATE ... SKIP LOCKED` + `report_missing_at IS NULL` → each call marked once (R3, R5).

## Test plan
TDD order: contracts and pure logic first, then service, then entry point. One row = one test.
- **TP01** (R7, E3, E4) `duration_from_ended_facts`: 10:00:00 → 10:01:35 = 95; 12.6 s → 13; `started_at` None → 0; `ended_at` before `started_at` → 0; `ended_at` None → 0 · `tests/test_report_timeout.py`
- **TP02** (R8, R9) `may_finalize_from_ended_facts`: (`ended`, False) True; (`ended`, True) False; `finalized`, `failed`, `in_progress`, `forwarding` with False → False · `tests/test_report_timeout.py`
- **TP03** (R11) `is_late_report`: `finalized`, `failed` → True; `ended`, `forwarding`, `in_progress`, `queued` → False · `tests/test_report_timeout.py`
- **TP04** (R11, E9) `build_report_enriched_payload("r-1", "finalized", {"summary": "Order late", "recording_url": "http://x/r.wav"})` → `{"call_report_id": "r-1", "previous_status": "finalized", "summary_present": True, "recording_present": True}`; with `summary: ""`, no `recording_url` → both False · `tests/test_report_timeout.py`
- **TP05** (R15) Regression guard (passes today, must keep passing): `should_finalize("ended", "call.report.missing")` True; `("finalized", ...)` False; `("failed", ...)` False; `can_move_to("forwarding", "ended")` True; `can_move_to("finalized", "ended")` False · `tests/test_report_timeout.py`
- **TP06** (R12, E10) `duration_drift_seconds(95, 120) == 25`, `(120, 95) == 25`, `(95, 95) == 0`, `(None, 120) == 120` (NULL = billed 0), `(95, None)` → None · `tests/test_report_timeout.py`
- **TP07** (R1, E12) Acme `forwarding` call with provider id, no markers, `updated_at` 61 min ago → returned by `fail_calls_missing_webhooks(in_progress_minutes=60)`, row `failed` / `missed_webhook_timeout`; a second `forwarding` call updated 30 min ago stays `forwarding` · `tests/test_call_repository.py`
- **TP08** (R1, E11) Regression guard on TP07's fixture: the same 61-min `forwarding` call but with a `call-event:<id>:call.ended` inbox marker → not returned, still `forwarding` · `tests/test_call_repository.py`
- **TP09** (R2) `ended` call without report, `updated_at` 2 h ago → not returned by `fail_calls_missing_webhooks`, status still `ended` · `tests/test_call_repository.py`
- **TP10** (R3) `ended` call 11 min old, no report → `mark_reports_missing(grace_minutes=10)` returns it with `tenant_id`, `call_job_id`, `started_at`, `ended_at`, `ended_reason`; row has `report_missing_at` set, status `ended`, `updated_at` unchanged · `tests/test_call_repository.py`
- **TP11** (R3) Not returned: `ended` 5 min old; `ended` with a `call_reports` row; `finalized` 1 h old; `forwarding` 1 h old · `tests/test_call_repository.py`
- **TP12** (R5, E13) Second `mark_reports_missing` on the same rows → returns none of the calls from TP10; acme and globex `ended` calls in the same run are both returned, each with its own `tenant_id` · `tests/test_call_repository.py`
- **TP13** (R4) `DispatchReconciler.reconcile_calls` with a fake repository returning one failed call and one missing-report call and a fake database whose single transaction records outbox inserts → outbox has one `call.failed` and one `call.report.missing` (`tenant_id`, `call_id`, `correlation_id` = call; payload `{"reason": "report_timeout", "ended_at": ISO, "started_at": ISO, "ended_reason": "customer-ended-call", "call_job_id": "<uuid>"}`), both in the same transaction; return value 2 · `tests/test_dispatch_reconciliation.py`
- **TP14** (R4) Missing-report row with `started_at` None and `call_job_id` None → payload `started_at: None`, `call_job_id: None` · `tests/test_dispatch_reconciliation.py`
- **TP15** (R4) `Settings(_env_file=None).report_grace_minutes == 10` (with `REPORT_GRACE_MINUTES` deleted from the environment); the fake repository's `mark_reports_missing` receives the configured value and returns rows only when `grace_minutes == settings.report_grace_minutes`, so `reconcile_calls` with `report_grace_minutes=3` emits the event only for the 3-minute fixture · `tests/test_dispatch_reconciliation.py`
- **TP16** (R6, R7) Acme `ended` call (started 10:00:00, ended 10:01:35, `customer-ended-call`, call job `dialed`), no report; `handle_event(call.report.missing)` → status `finalized`, `duration_seconds` 95, call job `completed`, outbox for the call has one `call.finalized` with `outcome: completed`, `duration_seconds: 95`, `ended_reason: customer-ended-call` · `tests/test_call_lifecycle_consumer.py`
- **TP17** (R7, E3) `ended` call with `started_at` NULL and `ended_reason` `customer-ended-call` → status `failed`, `duration_seconds` 0, one `call.finalized` with `outcome: failed`, `duration_seconds: 0` · `tests/test_call_lifecycle_consumer.py`
- **TP18** (R8, E1) `ended` call with a `call_reports` row → `call.report.missing` leaves status `ended` and writes no outbox event; then its `call.report.received` (duration 120) → `finalized`, `duration_seconds` 120, one `call.finalized` · `tests/test_call_lifecycle_consumer.py`
- **TP19** (R9) Call already `finalized` by its report → `call.report.missing` writes nothing, outbox still has exactly one `call.finalized`; same for an `in_progress` call (stays `in_progress`, no event) · `tests/test_call_lifecycle_consumer.py`
- **TP20** (R10, E7) `call.report.missing` with globex `tenant_id` for an acme call → no exception, acme row still `ended`, no outbox event for the call · `tests/test_call_lifecycle_consumer.py`
- **TP21** (R14, E6) Same `call.report.missing` delivered twice through `_handle_once` (database fake yielding savepoints) → first `success`, second `duplicate`; one `call.finalized` · `tests/test_call_lifecycle_consumer.py`
- **TP22** (R11, E2) After TP16's finalize-from-facts (summary NULL, duration 95), `call.report.received` with duration 120, summary `Order late`, transcript, `recording_url`, 2 messages → status `finalized`; `duration_seconds` 95; summary, transcript, recording filled; 2 `call_messages`; no new `call.finalized`; one `call.report.enriched` `{call_report_id, previous_status: "finalized", summary_present: true, recording_present: true}` · `tests/test_call_lifecycle_consumer.py`
- **TP23** (R11, R12, E8, E9) `failed` call already finalized as failed, `duration_seconds` NULL, summary `Dispatcher note` → late report with duration 120, summary `Report summary`, no recording → status `failed`, `duration_seconds` still NULL, summary stays `Dispatcher note`, one `call.report.enriched` with `previous_status: failed`, `recording_present: false`, no `call.finalized` · `tests/test_call_lifecycle_consumer.py`
- **TP24** (R14) Same late `call.report.received` delivered twice through `_handle_once` → one `call.report.enriched`, second delivery `duplicate` · `tests/test_call_lifecycle_consumer.py`
- **TP25** (R12, E10) TP22's late report (120 vs stored 95) → `REGISTRY.get_sample_value("late_report_duration_drift_seconds_sum")` grows by 25 and `_count` by 1; a late report whose duration equals the stored one → `_count` grows by 1 and `_sum` by 0 · `tests/test_call_lifecycle_consumer.py`
- **TP26** (R13) Regression guard: `ended` call, report arrives in time → `finalized` with report duration, one `call.finalized`, no `call.report.enriched` (today's path) · `tests/test_call_lifecycle_consumer.py`
- **TP27** (R16, E7) Regression guard: late `call.report.received` with globex `tenant_id` for an acme `finalized` call → raises `ValueError` (unknown call), acme row unchanged, no outbox event · `tests/test_call_lifecycle_consumer.py`
- **TP28** (R7, E5) `ended` call with `ended_reason` `customer-did-not-answer`, 30 s → `failed`; another with `assistant-forwarded-call`, 40 s → `finalized` with `outcome: transferred`; one `call.finalized` each · `tests/test_call_lifecycle_consumer.py`

- **TP29** (R7) Existing duration 7 on ended row with 95 s timestamps and conflicting event facts → duration and finalized payload stay 7; outcome uses stored row · `tests/test_call_lifecycle_consumer.py`
- **TP30** (R11) Late report fills empty-string summary/reason but preserves populated timestamps/transcript/recording · `tests/test_call_lifecycle_consumer.py`
- **TP31** (R12) Late report without duration enriches while histogram count and sum stay unchanged · `tests/test_call_lifecycle_consumer.py`
- **TP32** (R3) More eligible calls than limit → at most limit marked, remaining rows untouched · `tests/test_call_repository.py`
- **TP33** (R3, R5) A second transaction locks an eligible call → marking skips it, then marks it once after unlock · `tests/test_call_repository.py`
- **TP34** (R4) Missing-report row increments report_missing repair metric once · `tests/test_dispatch_reconciliation.py`

## Out of scope
- Asking the voice provider for the real call status before failing / timing out (P4) — T10 extends `reconcile_calls`.
- Post-call reaction to `call.report.enriched` (artifacts, summary) — T15.
- Removing the now-unused `missed_webhook_minutes` use for `ended` calls from docs / README §7 / ARCHITECTURE_REVIEW G3,
  G4 rows — T17.
- `services/call_dispatcher/README.md` and `routes.py` (not owned) — the route response shape is unchanged.

## Open questions
- **Q1** CONTRACTS.md is append-only for this wave, so the superseded sentences (`docs/CONTRACTS.md:135`, `:240`) stay
  until someone edits them — default: the T05 section names them as superseded; T17 removes them when it rewrites the
  docs — blocks: nothing.
- **Q2** A dispatcher-failed call that receives a late report had real talk time but was billed 0 — default: keep it
  unbilled (no credit / debit note), drift observed; T15 must accept `call.report.enriched` arriving before
  `call.finalized` when the `call.failed` is still pending — blocks: nothing.
- **Q3** Late report vs billed duration differ — default (decisions.md OPEN): keep the billed usage, keep the
  `call_reports` row, observe `late_report_duration_drift_seconds`, no credit note — blocks: R12.
- **Q4** Should `report_missing_at` be cleared if a report arrives afterwards? — default: no; it records that the
  dispatcher gave up waiting, which stays true — blocks: nothing.
- **Q5** contracts.md fixes the 017 index as `(tenant_id, status, updated_at) WHERE status IN ('ended','forwarding')`,
  but both reconcile queries run across tenants, so `(status, updated_at)` would serve them better — default: build
  exactly what contracts.md says (harmless, still filters the partial set); the feature owner may switch it before
  merge — blocks: nothing.
- **Q6** If the lifecycle keeps failing on `call.report.missing` (dead letter), nothing re-emits it because
  `report_missing_at` is set — default: recovery is `POST /api/dead-letters/{id}/replay`, already alerted by the
  scheduler `dead_letter_alerts` job (`docs/CONTRACTS.md:243`); no automatic re-emit — blocks: nothing.

## Verification
The exact commands, from `.claude/CLAUDE.md` § Verify, that prove this spec is done.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-05
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m shared.database.migrate   # applies 017 (IF NOT EXISTS) to the local Postgres
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_report_timeout.py tests/test_call_repository.py tests/test_dispatch_reconciliation.py tests/test_call_lifecycle_consumer.py tests/test_reconcile_calls_query.py tests/test_call_outcome.py tests/test_call_status.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-05 e71dc9b
# After merge, from the main checkout only (live path changed):
docker compose up -d --build migrate call-dispatcher call-lifecycle scheduler && docker compose ps
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
