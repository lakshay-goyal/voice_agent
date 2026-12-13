# Notes — Spec 05 missing report and forwarding reconcile (T05)

Facts from `feat/workflow-alignment` @ e71dc9b.

## Dispatcher reconcile today
- `services/call_dispatcher/reconciliation.py:169-209` `DispatchReconciler.reconcile_calls() -> int`: one transaction :180; `repository.fail_calls_missing_webhooks(connection, waiting_minutes=missed_webhook_minutes, in_progress_minutes=max(IN_PROGRESS_TIMEOUT_MINUTES=60, missed), reason="missed_webhook_timeout", limit=ROWS_PER_RUN=100)` :181-189; per row `self.events.new_event(EventType.CALL_FAILED, tenant, call_id, call_id, {reason, call_job_id, provider_call_id})` + `save_event_to_outbox` :190-203; `REPAIRS.labels(job="reconcile_calls", action="timed_out")` :204; returns count :209. Docstring :170-177.
- Constants :34-37. `job_events.py:33-43` `DispatchEvents.new_event(event_type, tenant_id, call_id, correlation_id, payload)` sets `source_service=settings.service_name`.
- Route `services/call_dispatcher/routes.py:71-73` `POST /jobs/reconcile-calls` → `RepairResult(repaired=await reconciler.reconcile_calls())` (routes.py NOT in T05 ownership).
- Facade `services/call_dispatcher/repository.py:196-206` → `call_repository.fail_calls_missing_webhooks`.
- SQL `services/call_dispatcher/call_repository.py:6-82`: `UPDATE calls SET status='failed', ended_reason=$3, updated_at=now() WHERE id IN (SELECT ... FOR UPDATE OF calls SKIP LOCKED LIMIT $4) RETURNING id, tenant_id, call_job_id, provider_call_id`. Branches: A :55-57 `queued|ringing` no markers > $1; B :59-61 `queued|ringing|in_progress` no ended marker > $2; C :63-64 `ended` > $1. Guards: provider id or job not pending/claimed/dialing :66-67; `NOT EXISTS call_reports` (tenant + call) :68-71. Markers joined tenant-scoped :45-52. `forwarding` in no branch (G4).
- Metrics `services/call_dispatcher/metrics.py:53` REPAIRS labels `["job","action"]` (metrics.py NOT owned; new label value needs no edit).
- Existing tests `tests/test_reconcile_calls_query.py:26-65` assert SQL text (NOT EXISTS call_reports, marker keys tenant-scoped) via `RecordingConnection.fetch`.

## Lifecycle today
- `services/call_lifecycle/consumer.py:67-75` interested types; dispatch table `self.handlers` :81-89; `handle_event` ignores missing call_id/tenant :91-99.
- `handle_call_ended` :123-140 → `_can_move_call(ENDED)` → `repository.mark_call_ended` (COALESCE ended_at/now, ended_reason) — no finalize.
- `handle_call_report_received` :142-176: `lock_call` :147, unknown call → `raise ValueError` (retry/dead-letter) :148-150; `should_finalize(status, event_type)` False → log + return (report ignored) :151-153; duration from payload :155; `ended_reason = payload or call` :157; `save_call_report` (overwrites duration/summary/transcript/recording_url, COALESCE times/reason) :159-170; `_save_conversation` :171; re-lock :174; `decide_call_outcome` :175; `finalizer.finalize` :176 (mark_job_completed default True).
- `handle_call_failed` :178-193: unknown call → warn + return; `finalize(..., OUTCOME_FAILED, reason, mark_job_completed=False)`.
- `_can_move_call` :233-266 lock + `can_move_to`; `_save_conversation` :268-281 (ON CONFLICT (call_id, position) DO NOTHING, repository.py:154-167). `_to_int_or_none` :284-288.
- `outcome.py:33-52` `decide_call_outcome` (forwarded → transferred; failed reasons; "error*"; duration == 0 → failed; else completed). `should_finalize` :55-68 (finalized → False; failed → only `call.failed`; else True). `parse_timestamp` :71-87.
- `call_status.py:24-48` order queued 0 < ringing 1 < in_progress 2 < forwarding 3 < ended 4 < finalized|failed 5; `can_move_to` strictly forward, unknown refused.
- `finalizer.py:38-85` `finalize(event, connection, call, outcome, ended_reason, mark_job_completed=True)`: guard `should_finalize(call.status, event.event_type)` :52-56; `set_final_call_status` (failed if outcome failed else finalized) :62-63; job completed :65-66; `count_tool_invocations` :68; `call.finalized` follow-up payload `{customer_id, call_job_id, direction, outcome, duration_seconds: call.duration_seconds or 0, ended_reason, summary, tool_call_count}` :70-85.
- `repository.py`: `lock_call` :24-37 (tenant + id, FOR UPDATE); `mark_call_ended` :79-100; `save_call_report` :103-142; `set_final_call_status` :176-193; `mark_call_job_completed` :196-201. All tenant-scoped.
- `metrics.py` counters `call_lifecycle_calls_finalized_total{outcome}`, `call_lifecycle_transfers_total{stage}`.
- No lifecycle consumer tests exist (only `tests/test_call_outcome.py`, `tests/test_call_status.py` — pure).

## Reports
- `db/migrations/015_post_call_processing.sql:14-27` `call_reports` (UNIQUE (tenant_id, call_id); ended_reason, started_at, ended_at, duration_seconds, summary, transcript, recording_url).
- API saves the report whatever the call status: `services/api_service/webhooks/call_envelope.py:213-255` `insert_call_report` ON CONFLICT (tenant_id, call_id) DO NOTHING; duplicate → no event :245-250; else `call.report.received` with `call_report_id` :252-255.
- `calls` columns `started_at, ended_at, duration_seconds INT, summary, transcript, recording_url` (`db/migrations/001_initial_schema.sql:90-96`).

## Billing
- `services/usage_metering/consumer.py:80-131`: `call.finalized` with duration 0 skipped; source key `voice:<call_id>` unique → second finalize = duplicate, no event. A late report emits NO `call.finalized`, so nothing new is billed.

## Migrations
- Last applied file `db/migrations/015_post_call_processing.sql`; runner applies any unapplied file in name order (`shared/database/migrate.py`), so 017 may be applied before 016.
- Reference migration style: `015_post_call_processing.sql:1-11` header comment.

## Contracts / decisions
- contracts.md: `call.report.missing` producer dispatcher, consumer lifecycle, payload `{reason: "report_timeout", ended_at, started_at, ended_reason, call_job_id}`, once per call via marker; `call.report.enriched` producer lifecycle, consumer post-call (T15), payload `{call_report_id, previous_status, summary_present: bool, recording_present: bool}`, once per `call_reports` row; `call.failed` now also for `forwarding`. Migration `017_report_timeouts.sql`: `calls.report_missing_at TIMESTAMPTZ NULL` + partial index `(tenant_id, status, updated_at) WHERE status IN ('ended','forwarding')`. Setting `report_grace_minutes: int = 10`.
- decisions.md: lifecycle is the only writer of final status (dispatcher never finalizes); outcome from `decide_call_outcome(ended_reason, ended_at - started_at)`; late report never changes billing; OPEN: late report duration drift → keep billed usage, `call_reports` row, metric `late_report_duration_drift_seconds`, no credit note.
- PRD prd.md:21-24 says outcome `completed`; decisions.md overrides with `decide_call_outcome`.
- CONTRACTS.md text to supersede: :135 ("ended without a report for `missed_webhook_minutes` is failed"), :240 (`reconcile_calls` row), :122 (lifecycle consumes / emits), :132 status chain.
- T10 (wave 2) adds the provider poll to `reconciliation.py`/`call_repository.py`; T15 (wave 3) consumes `call.report.enriched`.
