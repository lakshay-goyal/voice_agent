# Spec 15 — Late report enrichment

Feature: 001-architecture-revamp · Task: T15 · Tier: deep · P: P2 · Depends: T05, T11

## Problem
T05 lets call-lifecycle accept an end-of-call report that arrives after the call was finalized from `call.ended` facts
(or failed): it copies the report into empty call columns and emits `call.report.enriched`. Nobody consumes that event,
so the late transcript and recording are never archived (the post-call artifacts step ran when there was nothing to
store), and the provider summary never reaches `calls.summary`, because post-call had already written a generated one
(`analysis/summary.py:57-79`, `repository.py:132-147`) and T05 only fills empty columns. When this task is done the
post-call processor reacts to `call.report.enriched` in one short database transaction: it requests the artifacts that
are still missing and registers the provider summary in place of the generated one (Q3 default), and never
re-notifies, re-books callbacks, re-syncs the CRM or touches billing.

## Requirements
- **R1** (P2) The `PostCallProcessorConsumer` shall be interested in `call.report.enriched` and dispatch it through
  `self.handlers` to `LateReportStep.handle_prepared`, with no preparer (no network I/O); `prepared` is always None and
  is ignored.
- **R2** (P2) When `call.report.enriched` arrives, the post-call processor shall lock the call row of the event's tenant
  joined with the `call_reports` row whose id is the payload's `call_report_id`, in the consumer transaction.
- **R3** (P2) When the locked call has a non-empty transcript (truthiness, as spec 11) or at least one `call_messages`
  row and no `transcript` artifact row, or has a recording URL and no `recording` artifact row, the post-call processor
  shall save one `post_call.artifacts_requested` (`build_artifacts_requested_payload(recording_url, has_transcript)`,
  T11) as a follow-up of the enriched event; otherwise it shall save none.
- **R4** (P2) When the call's `post_processed_at` is set, the report summary is non-blank and the call summary (both
  stripped) differs from it, the post-call processor shall set `calls.summary` to the stripped report summary.
- **R5** (P2) While the call's `post_processed_at` is NULL, the post-call processor shall not change `calls.summary`
  (the pending analysis keeps the summary T05 copied).
- **R6** (P2) The late-report handler shall save no `call.finalized`, `call.post_processed`, `notification.requested`,
  `call_job.scheduled`, `post_call.analysis_requested` or `post_call.crm_update_requested` event and change no column
  other than `calls.summary` / `calls.updated_at`.
- **R7** (P2) If the payload's `call_report_id` is missing or not a UUID, then the post-call processor shall raise
  `ValueError("call.report.enriched without a valid call_report_id")` before any SQL that uses it; and if no call of the
  event's tenant has a report with that id (unknown call, another tenant's call or report, report of another call), it
  shall raise `ValueError("call.report.enriched for unknown call or report")`; in both cases no row or event is written.
- **R8** (P2) When the same `call.report.enriched` event is delivered twice, the second delivery shall be a
  `duplicate` with no effect; when a second enriched event (new id) names the same report, the handler shall request
  artifacts only for kinds still without a row, and when both rows exist and the summary is already registered it shall
  save no event and change no row.
- **R9** (P2) For each handled event that does not raise, the handler shall count `post_call_late_reports_total{result}`
  once with result `artifacts_requested`, `summary_registered`, `both` or `nothing_to_do` (`summary_registered` from the
  bool returned by `replace_call_summary`), and log `tenant_id`, `call_id`, `call_report_id`, `summary_present`,
  `recording_present` and the result — never summary or transcript text.
- **R10** (P2) If the event has no `tenant_id` or `call_id`, then the post-call processor shall warn and write nothing
  (inherited from spec 11 R17).
- **R11** (P2) `replace_call_summary` shall change the row only for the given tenant, only when `post_processed_at` is
  set and the stored summary differs, and return whether a row changed.

## Decisions
- Registering the provider summary in place of the generated one is how this spec reads workflow.md's "fills an empty
  summary": post-call never leaves `calls.summary` empty (`summary.py:57-79` never returns empty; conclusions
  `COALESCE(NULLIF(summary, ''), $5)`), so after post-processing the summary is either the report's or a generated one;
  a late report is the call's only report (`call_reports` UNIQUE `(tenant_id, call_id)`), so a different stripped value
  can only be generated text, and A8 says the provider summary is "registered as is" (`docs/CONTRACTS.md:278`). It
  overwrites text already shown on the dashboard only; e-mails/SMS and the CRM keep the generated text. This is an
  interpretation, so it is Q3 with this default and an `OPEN:` line in decisions.md.
- DB-only, no re-analysis: intent and resolution stay as concluded (they drove callbacks, notifications and the CRM,
  which must not run again); re-running the analyzer would cost an LLM call for no follow-up — source: task brief
  "never re-run notifications, callbacks or CRM; never re-bill".
- The decision whether to request artifacts reads the database, not the payload flags (`summary_present`,
  `recording_present` are logged only): the payload says nothing about the transcript or lines, and T05 copied the
  values before emitting — source: spec 05 Contracts.
- Artifacts are requested only while a kind is still missing; a recording whose download failed earlier (spec 11 R5,
  no retry) is requested again by a new-id enriched event, which T05 emits once per `call_reports` row (contracts.md) —
  so at most one extra attempt.
- Unknown / wrong-tenant / malformed report id → `ValueError`, like post-call's other events (spec 11 R3); the id is
  parsed with `parse_uuid_or_none` (`handoff.py:67-77`) so a malformed id never reaches SQL.
- The enriched event may arrive before the call is post-processed (spec 05 Q2): artifacts are still requested (the
  artifacts step runs independently of the analysis), the summary is left to the analysis (R5), which keeps T05's copy
  through `COALESCE(NULLIF(summary, ''), ...)`. T05 copies and emits in one transaction under its own row lock
  (`services/call_lifecycle/repository.py:24-37`), so the only race is "analysis commits before T05 locks", which is E1.
- Lock order matches the analysis handler (call row `FOR UPDATE`) — source: `repository.py:14-52`.
- SQL in `repository.py`, the counter in `metrics.py` (CLAUDE.md Layers) although workflow.md W3 gives T15 only
  `consumer.py` and `late_report.py`; no other wave-3 task owns those two files — Q1, which blocks Changes 2-3 until the
  feature lead records the wider ownership.

## Contracts
Consumer (`services/post_call_processor/consumer.py`, change to T11's class):
```python
interested_event_types = {...T11's five..., EventType.CALL_REPORT_ENRICHED}
self.late_report_step = LateReportStep(settings)
self.handlers[EventType.CALL_REPORT_ENRICHED] = self.late_report_step.handle_prepared   # no entry in self.preparers
```
Handler (`services/post_call_processor/late_report.py`, new):
```python
LATE_REPORT_RESULTS = ("artifacts_requested", "summary_registered", "both", "nothing_to_do")
INVALID_REPORT_ID_MESSAGE = "call.report.enriched without a valid call_report_id"
UNKNOWN_REPORT_MESSAGE = "call.report.enriched for unknown call or report"

def summary_to_register(post_processed: bool, call_summary: str | None, report_summary: str | None) -> str | None
    # stripped report summary when post_processed and it is non-blank and != stripped call_summary; else None

def late_report_result(artifacts_requested: bool, summary_registered: bool) -> str   # one of LATE_REPORT_RESULTS

class LateReportStep:
    def __init__(self, settings: Settings)
    async def handle_prepared(self, event: DomainEvent, connection: asyncpg.Connection, prepared: Any) -> None
        # prepared is ignored (always None)
        # 1 call_report_id = parse_uuid_or_none(payload.get("call_report_id")); None -> ValueError(INVALID_REPORT_ID_MESSAGE)
        # 2 row = lock_late_report(...); None -> ValueError(UNKNOWN_REPORT_MESSAGE)
        # 3 has_transcript = bool(row.transcript) or call_has_messages(...)
        #   missing = (has_transcript and not call_artifact_exists(..., "transcript"))
        #             or (row.recording_url and not call_artifact_exists(..., "recording"))
        #   missing -> save_event_to_outbox(event.create_follow_up(POST_CALL_ARTIFACTS_REQUESTED,
        #                 build_artifacts_requested_payload(row.recording_url, has_transcript), settings.service_name))
        # 4 summary = summary_to_register(row.post_processed_at is not None, row.call_summary, row.report_summary)
        #   summary_registered = summary is not None and await replace_call_summary(...)
        # 5 metric + log (R9)
```
Repository (`services/post_call_processor/repository.py`, appended; Q1):
```python
async def lock_late_report(connection, tenant_id: str, call_id: str, call_report_id: UUID) -> Record | None
    # SELECT calls.post_processed_at, calls.summary AS call_summary,
    #        COALESCE(calls.transcript, call_reports.transcript)       AS transcript,
    #        COALESCE(calls.recording_url, call_reports.recording_url) AS recording_url,
    #        call_reports.summary AS report_summary
    # FROM calls
    # JOIN call_reports ON call_reports.tenant_id = calls.tenant_id AND call_reports.call_id = calls.id
    # WHERE calls.tenant_id = $1 AND calls.id = $2 AND call_reports.id = $3
    # FOR UPDATE OF calls
async def replace_call_summary(connection, tenant_id: str, call_id: str, summary: str) -> bool
    # UPDATE calls SET summary = $3, updated_at = now()
    # WHERE tenant_id = $1 AND id = $2 AND post_processed_at IS NOT NULL AND summary IS DISTINCT FROM $3
    # -> True when one row changed
```
Metric (`services/post_call_processor/metrics.py`, appended; Q1):
```python
POST_CALL_LATE_REPORTS = Counter("post_call_late_reports_total",
    "call.report.enriched handled by post-call, by result (artifacts_requested / summary_registered / both / nothing_to_do)",
    ["result"])
```
`docs/CONTRACTS.md` appended block "Late report enrichment in post-call (001 T15)": "Who consumes what" row
`| post-call-processor (001 T15 addition) | also call.report.enriched (emits post_call.artifacts_requested while an
artifact kind is missing; registers the provider summary in place of a generated one; never notifications, callbacks,
CRM, call.post_processed or billing) |`; the summary rule; that the CRM entry, the sent summary and an already archived
`transcript.json` keep the generated text.

## Changes
1. `docs/CONTRACTS.md` — append the T15 block above.
2. `services/post_call_processor/repository.py` — append `lock_late_report`, `replace_call_summary` (Q1).
3. `services/post_call_processor/metrics.py` — append `POST_CALL_LATE_REPORTS` (Q1).
4. `services/post_call_processor/late_report.py` (new) — pure helpers + `LateReportStep`, modelled on T11's
   `finalized.py` (DB-only handler) and `handoff.py` (id parsing, logging).
5. `services/post_call_processor/consumer.py` — interested type, `self.late_report_step`, handler entry; module docstring line.
6. `tests/test_post_call_late_report.py` (new) — TP01-TP14 and TP17-TP19: TP01-TP02 pure; the rest Postgres through
   `PostCallProcessorConsumer._handle_once`, same fixture pattern as spec 11 (rolled-back outer transaction,
   `SavepointDatabase`, two throwaway tenants, outbox rows read back by `envelope->>'call_id'`); each test inserts the
   call (`status` `finalized` or `failed`), its `call_reports` row and, as the case needs, `call_messages`,
   `call_artifacts` rows and `post_processed_at`, i.e. the state T05 leaves behind. Module docstring and
   `os.environ.setdefault("TELEMETRY_ENABLED", "false")` like the siblings.
7. `tests/test_post_call_repository.py` (T11's file) — add TP15-TP16 for the two repository functions.

## Edge cases
- **E1** Call finalized from `call.ended` facts and post-processed with a generated summary before T05 locked the row;
  late report brings transcript, lines, recording and a summary → one artifacts request, summary replaced (R3, R4).
- **E2** Late report with no summary (blank) and no recording, only a transcript → artifacts request, summary unchanged (R3, R4).
- **E3** Report summary equal to the call summary up to surrounding spaces → no update (R4).
- **E4** Enriched before post-processing (`post_processed_at` NULL, `call.failed` still pending) → artifacts request,
  summary untouched (R3, R5).
- **E5** Both artifact rows already exist → no request (R3).
- **E6** One kind's row exists, the other missing (either way round) → request (R3).
- **E7** Duplicate delivery → `duplicate`; second event id for the same report → only missing kinds requested (R8).
- **E8** Another tenant's event, a report of another call, or tenant B's own call with tenant A's report id → `ValueError`, nothing written (R7).
- **E9** `call_report_id` missing or `"not-a-uuid"` → `ValueError` before any SQL with that value (R7).
- **E10** `previous_status: failed` call (dispatcher-failed, billed 0) → same handling; no `call.finalized`, so usage
  metering is never triggered again (R6).
- **E11** Empty late report (no transcript, no lines, no recording, blank summary; spec 05 E9) → no event, no change (R3, R4).
- **E12** Lines only (`transcript` NULL) → `has_transcript: true` (R3).
- **E13** Earlier recording download failed (no `recording` row) → a new-id enriched event requests it again (R8).
- **E14** Event without `tenant_id` / `call_id` → warning, nothing written (R10).

## Test plan
TDD order: contracts and pure logic first, then service, then entry point. One row = one test.
- **TP01** (R4, R5) `summary_to_register(True, "No conversation was recorded for this call.", "  Order late  ")` → `"Order late"`; `(True, "Order late ", "Order late")` → None; `(True, "x", "   ")` → None; `(True, "x", None)` → None; `(False, None, "Order late")` → None; `(True, None, "Order late")` → `"Order late"` · `tests/test_post_call_late_report.py`
- **TP02** (R9) `late_report_result` for the four (bool, bool) pairs → `both`, `artifacts_requested`, `summary_registered`, `nothing_to_do` · `tests/test_post_call_late_report.py`
- **TP03** (R1) `call.report.enriched` is in `PostCallProcessorConsumer.interested_event_types` and in `consumer.handlers`; `await consumer.prepare(enriched_event)` returns None · `tests/test_post_call_late_report.py`
- **TP04** (R2, R3, R4, R6, R9, E1) Post-processed call (generated summary, no artifact rows) with a late report (transcript, 2 lines, recording URL, summary `Order late`) → `success`; outbox for the call holds exactly one new event, `post_call.artifacts_requested {recording_url: <url>, has_transcript: true}` with `causation_id` = the enriched event id; `calls.summary == "Order late"`; a full-row snapshot of `calls` taken before equals the row after except `summary` and `updated_at`; `post_call_late_reports_total{both}` +1; `caplog` has the handler's record with `result == "both"` and no record containing `Order late` · `tests/test_post_call_late_report.py`
- **TP05** (R6, E10) TP04 with `status='failed'`, `duration_seconds` NULL, payload `previous_status: failed` → `success`, exactly one `post_call.artifacts_requested`, summary replaced, `{both}` +1; outbox holds no `call.finalized`, `call.post_processed`, `notification.requested`, `call_job.scheduled`, `post_call.analysis_requested` or `post_call.crm_update_requested`; `duration_seconds` still NULL · `tests/test_post_call_late_report.py`
- **TP06** (R3, R4, E2) Late report with transcript only, blank summary → one artifacts request with `recording_url: null, has_transcript: true`; summary unchanged; result `artifacts_requested` · `tests/test_post_call_late_report.py`
- **TP07** (R4, E3) Call summary `"Order late"`, report summary `" Order late "`, both artifact rows present → no event, summary unchanged, result `nothing_to_do` · `tests/test_post_call_late_report.py`
- **TP08** (R3, R5, E4) `post_processed_at` NULL, `calls.summary` = report summary (T05 copy), transcript and recording present, no artifact rows → one artifacts request; summary unchanged · `tests/test_post_call_late_report.py`
- **TP09** (R3, E5) Both artifact rows exist, summary generated → no artifacts request, summary replaced, result `summary_registered` · `tests/test_post_call_late_report.py`
- **TP10** (R3, E6) Recording row exists, transcript row missing, transcript present → one request; and (separate call) transcript row exists, recording URL without row → one request · `tests/test_post_call_late_report.py`
- **TP11** (R8, E7, E13) TP04's event through `_handle_once` twice → second returns `duplicate`, still one artifacts request; then insert only the `transcript` row (the recording download "failed") and handle a second enriched event with a new id for the same report → one more artifacts request, summary unchanged, result `artifacts_requested`; insert the `recording` row and handle a third new-id event → no new outbox row, `nothing_to_do` +1 · `tests/test_post_call_late_report.py`
- **TP12** (R7, E8) Enriched event with tenant B and tenant A's call id; and tenant B's own call with tenant A's `call_report_id` → `_handle_once` raises `ValueError` with `UNKNOWN_REPORT_MESSAGE` each; no outbox row, no `processed_events` row, both calls' summaries unchanged, `post_call_late_reports_total` unchanged · `tests/test_post_call_late_report.py`
- **TP13** (R7, E8) `call_report_id` of another call of the same tenant → `ValueError` with `UNKNOWN_REPORT_MESSAGE`, nothing written · `tests/test_post_call_late_report.py`
- **TP14** (R7, E9) Payload without `call_report_id`, and with `"not-a-uuid"` → the raised exception has `type(exc) is ValueError` (not `asyncpg.DataError`) and message `INVALID_REPORT_ID_MESSAGE`; no outbox row · `tests/test_post_call_late_report.py`
- **TP15** (R2) Structural guard with a `RecordingConnection` (as `tests/test_reconcile_calls_query.py`): the SQL `lock_late_report` sends, whitespace-normalised, contains `call_reports.tenant_id = calls.tenant_id AND call_reports.call_id = calls.id` and `WHERE calls.tenant_id = $1 AND calls.id = $2 AND call_reports.id = $3`, and ends with `FOR UPDATE OF calls` · `tests/test_post_call_repository.py`
- **TP16** (R11) Postgres: `replace_call_summary` → True and summary set for a post-processed call; same value again → False; other tenant's id → False and row unchanged; `post_processed_at` NULL → False and row unchanged · `tests/test_post_call_repository.py`
- **TP17** (R3, R4, E11) Empty late report (no transcript, no lines, no recording, blank summary) on a post-processed call → `success`, no outbox row, summary unchanged, `nothing_to_do` +1 · `tests/test_post_call_late_report.py`
- **TP18** (R3, E12) `transcript` NULL with 2 `call_messages` rows, no artifact rows → one request with `has_transcript: true` · `tests/test_post_call_late_report.py`
- **TP19** (R10, E14) Enriched event without `call_id` → `success`, no outbox row, counter unchanged (spec 11 TP33 covers the shared path) · `tests/test_post_call_late_report.py`

- **TP20** (R3) Recording-only report, no transcript/messages and blank summary → one artifacts request with has_transcript false; summary unchanged · `tests/test_post_call_late_report.py`
- **TP21** (R3, R9) Presence flags false but DB transcript/recording/summary present → artifacts and summary registered, supplied flags logged false · `tests/test_post_call_late_report.py`
- **TP22** (R2, R6, R8) Summary-write failure after artifact outbox save → rollback claim, outbox and summary; same event retry succeeds once · `tests/test_post_call_late_report.py`

## Out of scope
- Copying the report onto the call, drift metric, emitting `call.report.enriched` — T05.
- Re-sending the CRM record or the customer summary with the provider text — Q2.
- Rewriting an already archived `transcript.json` (it keeps the generated summary when its row existed) — accepted, Q2.
- Re-analysing intent / resolution from the late transcript — not done (Decisions).
- `services/post_call_processor/README.md` / `__init__.py` mention of the fifth handler, `docs/ARCHITECTURE_REVIEW.md`
  G3 / E10 rows, demo checks — T17 (or T15 if Q1 widens ownership).

## Open questions
- **Q1** ANSWERED 2026-11-30 (decisions.md: T15 owns repository.py, metrics.py, tests/test_post_call_repository.py; no longer blocks). workflow.md W3 gives T15 only `consumer.py` and `late_report.py`, but the layer rules put SQL in `repository.py`
  and counters in `metrics.py` — default: T15 appends two functions to `repository.py`, one counter to `metrics.py` and
  rows to `tests/test_post_call_repository.py`; no other wave-3 task owns them (T14 = `analysis/*`), so nothing
  conflicts; recorded as `OPEN:` in decisions.md for the feature lead to confirm (and update workflow.md W3) before the
  worktree is created — blocks: Changes 2-3, 7.
- **Q2** The CRM entry, the customer's summary e-mail/SMS and an already archived transcript document keep the generated
  summary — default: accept (never re-notify, never re-sync CRM per task brief) — blocks: nothing.
- **Q3** ANSWERED 2026-11-30 (decisions.md: replace generated summary; no longer blocks). workflow.md says "fills an empty summary"; post-call never leaves it empty, so this spec replaces a generated
  summary with the late provider summary — default: replace (R4), dashboard only; alternative: do nothing for the
  summary — blocks: R4.
- **Q4** Should a late report re-run the analysis when the call was classified from no conversation (intent `other`)?
  — default: no (DB-only; the classification drove follow-ups already sent) — blocks: nothing.

## Verification
The exact commands, from `.claude/CLAUDE.md` § Verify, that prove this spec is done.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-15
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m shared.database.migrate   # no new migration; base must include 017 and 020
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_post_call_late_report.py tests/test_post_call_consumer.py tests/test_post_call_repository.py tests/test_post_call_handoff.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-15 "$(git -C /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-15 merge-base HEAD feat/workflow-alignment)"   # base = BASE branch in decisions.md
# After merge, from the main checkout only (post-call runtime changed):
docker compose up -d --build post-call-processor && docker compose ps
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
