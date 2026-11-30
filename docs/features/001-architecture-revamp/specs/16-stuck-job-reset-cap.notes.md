# Notes — Spec 16 stuck-job reset cap (T16)

Facts from `feat/workflow-alignment` @ e71dc9b, plus specs 05 and 10 (merged before wave 3; `reconciliation.py` as they leave it).

## Recovery today
- `services/call_dispatcher/reconciliation.py:140-164` `recover_stuck_jobs() -> int`: one transaction :142; facade
  `reset_stuck_claimed_jobs(connection, settings.stuck_job_minutes, ROWS_PER_RUN)` :143-145; per row a `call_job.failed`
  `{call_job_id, error: "stuck in claimed (dispatcher stopped before dialing)", attempt, will_retry: True,
  next_attempt_at: scheduled_at ISO}` with `call_id=None`, `correlation_id = job id` :146-161; `REPAIRS{recover_stuck_jobs, reset}` :162;
  returns `len(reset_jobs)` :164. Module docstring item 2 :10-12.
- SQL `services/call_dispatcher/call_job_repository.py:113-136` `reset_stuck_claimed_jobs(connection, stuck_minutes, limit)`:
  `UPDATE call_jobs SET status='pending', scheduled_at=now(), last_error='reset by recovery: stuck in claimed', updated_at=now()
  WHERE id IN (SELECT id FROM call_jobs WHERE status='claimed' AND claimed_at < now()-stuck LIMIT $2 FOR UPDATE SKIP LOCKED)
  RETURNING id, tenant_id, attempts, scheduled_at` — no counter, no cap, cross-tenant scan (no tenant filter).
- Facade `services/call_dispatcher/repository.py:188-194` `reset_stuck_claimed_jobs`; only caller reconciliation.py:143
  (grep: no test calls it).
- Route `services/call_dispatcher/routes.py:63-65` `POST /jobs/recover-stuck-jobs` → `RepairResult(repaired=int)` (not owned).
- Scheduler job `recover_stuck_jobs` every 60 s (`services/scheduler/jobs/registry.py:32-37`).
- Settings `stuck_job_minutes = 5`, `max_call_attempts = 3` (`shared/config.py:59-60`).

## Existing give-up path (dial failures)
- `services/call_dispatcher/job_events.py:61-111` `DialFailureRecorder.record(connection, job, call_id, dial_idempotency_key,
  attempt, error_message, retry_delay_seconds=None) -> bool`: `will_retry = attempt < max_call_attempts` :73 (no override);
  give-up → `repository.mark_job_failed(connection, tenant, job id, call_id, key, error)` :84-86; `call_job.failed
  {call_job_id, error, attempt, will_retry, next_attempt_at}` :88-100; when not retrying and `call_id` → `call.failed
  {reason: error, call_job_id, provider_call_id: None}` :102-109; `CALL_JOBS_FAILED{will_retry}` :111.
  `job_events.py` is NOT in T16's files (workflow.md W3), and no W3 task owns it.
- `mark_job_failed` `services/call_dispatcher/dial_attempt_repository.py:156-184`: job `failed` + `last_error`
  (tenant-scoped); call `failed`, `ended_reason='error'` only when still `queued`/`ringing`; finishes the dial attempt when a
  key is given. Facade `repository.py:148-159`.
- `DispatchEvents.new_event` `job_events.py:33-43`.
- Metrics `services/call_dispatcher/metrics.py:22-26` `CALL_JOBS_FAILED{will_retry}`, `:50-54` `REPAIRS{job, action}`
  (metrics.py not owned; new label values need no edit).

## Claimed jobs
- Claim `call_job_repository.py:12-35` pending → claimed (`claimed_at = now()`); dispatcher steps
  `services/call_dispatcher/dispatcher.py:1-19`: claimed → (eligibility) → `dialing` + calls row in one transaction
  (`check_and_prepare` :121-190). A job stuck `claimed` has no open dial attempt; `call_jobs.call_id` may point at a call
  of an earlier attempt (retry reuses an undialed queued call — `tests/test_dispatch_repository.py:96-123`).
- `call_jobs` columns `001_initial_schema.sql:59-72` (+ `tenant_id` 002, `dial_idempotency_key`, `dialing_started_at` 006,
  `redial_*` 013); partial index `idx_call_jobs_claimed (claimed_at) WHERE status='claimed'` (`006_dispatch.sql:28`).
- Column-add reference `db/migrations/013_redials.sql:11-16` (`ADD COLUMN IF NOT EXISTS ... INT NOT NULL DEFAULT 0` + CHECK).

## Task queue (consumer of call_job.failed)
- `services/task_queue/commands.py:41-44`: `call_job.failed` with `will_retry is not True` → no task. Consumer comment
  `services/task_queue/consumer.py:38`. Existing test `tests/test_task_queue.py:178` `test_final_failure_creates_no_task`.
  No task-queue change is needed.
- Scheduler `requeue_overdue_jobs` re-emits only for `pending` jobs (`docs/CONTRACTS.md:242`), so a `failed` job is not
  requeued.

## Lifecycle on call.failed
- `services/call_lifecycle/consumer.py:178-193` `handle_call_failed`: unknown call → warn + return; else finalize with
  outcome failed (`should_finalize` refuses already final calls, `outcome.py:55-68`).

## CONTRACTS.md today
- `docs/CONTRACTS.md:88` `call_job.failed` payload `{call_job_id, error, attempt, will_retry, next_attempt_at | null}`.
- `:128` task-queue consumes `call_job.failed` (only `will_retry=true`); `:138` call_jobs status values;
  `:238` `recover_stuck_jobs` job row. Migration 022 reserved for T16 by contracts.md.

## Tests (from earlier specs)
- `tests/test_dispatch_reconciliation.py` (spec 05 created it; spec 10 extended it, fakes + Postgres rows with
  `SavepointDatabase`). `tests/test_call_job_repository.py` does not exist.
