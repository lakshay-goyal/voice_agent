# Review 09 — Two-phase notification delivery
Base 94487f1 · files 19 · tier deep

Read every changed source/test/documentation line, including the eight untracked files, and read the changed Python modules in full. Reviewed against the main spec (R1–R21, TP01–TP41), manifest, matching rules and callers.

## Findings

- **F1 · major · tests** `tests/test_notification_stuck_sweep.py:152-162` — intent: prove an expired alert-sourced notification does not create another alert. Failure: the test counts every Acme alert before/after a real cross-tenant sweep and asserts the counts are equal. If an unrelated Acme `notification.requested` row is already expired (a supported running-stack candidate under spec Changes18), the sweep correctly emits one warning for that unrelated row, and TP29 fails at line162 despite correctly excluding the test's alert-sourced row. Independently reproduced using an additional expired non-alert row inside the rollback fixture; no fixture committed. Fix: scope this test's sweep candidates to its own alert-sourced row, or assert only alerts involving the test row and add a separately isolated all-alert-tenant assertion. The existing no-alert-for-this-id assertion at line158 already avoids the false positive. Correct the TDD isolation with an explicit recorded snapshot update rather than silently changing a frozen test during implementation.

  → fixed in `tests/test_notification_stuck_sweep.py:153` (test: `tests/test_notification_stuck_sweep.py::test_tp29_stuck_alerts_do_not_create_alert_loops`). Lead corrected the test in an explicit TDD revisit: restrict the candidate scan to its alert-only row, retain every assertion, reprove BASE red, and refresh the snapshot. Fixer independently reconstructed the previous TP29 in memory and reproduced its failure with an unrelated expired non-alert row; the corrected test passes with that same ambient row. All fixtures rolled back.

## Checked and fine

- Spec coverage: R1–R21 have implementations and TP01–TP41 have named behavioral tests. Result recording deliberately happens in prepare's own transaction, as the spec requires; both consumer hooks write nothing. No implementation added outside the listed ownership.
- Correctness: the source-event UNIQUE plus pending-only UPDATE commits the durable claim before provider I/O; every terminal state skips. The record requires sending and atomically saves its follow-up; a competing processed-events winner cannot discard the result. A sweep winner leaves late results unknown. No production correctness finding.
- Layers: SQL stays in notification repository, request builders dispatch by event type, sweeper owns repair decisions, routes call the sweeper, startup composes through run_worker. Existing sender factories, event envelope/outbox, tenant UUID helper and internal authentication are reused.
- Errors and validation: invalid UUIDs return before repository access; unknown tenants fail the FK. Delivery failures become masked results; database/outbox errors propagate and roll back the record. Sweeper errors propagate to the HTTP/runner boundary, retaining earlier tenant commits. No broad catch added to feature code.
- Security and tenancy: all notification writes scope tenant/id or tenant/source, skip status reads are tenant-scoped, and the only cross-tenant scan is the documented id/owner-only repair scan. Sweep HTTP authentication fails closed. Alert aggregation excludes recipients and alert-sourced rows. Provider errors and recipients are masked in added logs/spans.
- Data: additive migration019 has the specified nullable clock, index and status CHECK. No applied migration edited. Scan is bounded at200; writes recheck status/age/tenant. Per-row updates/outbox writes are the specified bounded repair algorithm, in one transaction per tenant. Concurrent sweeps cannot re-mark a row after status changes.
- Metrics: sent/failed and alert outcome metrics increment after the result transaction exits; unknown metrics increment after the tenant repair transaction exits. TP37 tests both provider outcomes with an outbox failure after status UPDATE, proving rollback and no result metrics. TP40 proves aggregate-alert failure rolls back the tenant batch. No post-commit metric finding.
- Tests: duplicate delivery, wrong tenant, competing preparation, processed-event race, failed claim, failed record, masked permanent failure, retry, late result, missing address, sweep age/status guards, tenant failure and rollback paths covered. Test data uses rollback/savepoints with no live outbox fixtures committed. F1 is the one incorrect ambient-data assumption identified.
- Blast radius: searched imports/callers of removed create_pending_notification and changed mark_notification_sent/failed; only the updated consumer owns production calls. Existing alert delivery tests retain their interface. Scheduler uses the new default URL and HTTP job; worker factory mounts the route.
- Scope limitations: accepted spec Q6 remains: canceling a timed-out SMTP attempt does not stop its background thread, so provider-level duplicates within one delivery remain possible. This is documented and outside T09; durable claims prevent a fresh event delivery from initiating another send. No claim of real-provider exactly-once behavior.

## Reviewer verification

- Owned tests plus scheduler/base-consumer suite: **pass**,74 passed/no skips (5.14 s), one existing Starlette/AnyIO deprecation warning.
- `bash .claude/scripts/repo-checks.sh . 94487f1`: **pass**, OK.
- Frozen-test guard against main tests/09-tests.sha: **pass**, OK.
- `git diff --check`: **pass**.
- F1 ambient-candidate reproduction: **confirmed**, TP29 AssertionError at line162 when one unrelated expired non-alert row is present under the rollback fixture; all changes rolled back.
- Full verifier: not rerun by reviewer; lead's execute evidence records1092 passed/no skips,79.79% coverage plus lint/format/Mypy8/structure/compileall. Lead must run confirmation after any correction.
- Docker rebuild, live scheduler HTTP probe and demo: not run by reviewer; belong to main checkout post-merge and are pending. Real SMTP/Twilio not exercised. Passing local checks does not establish all production behavior.

## Lead confirmation
F1 confirmed: reproduced with an unrelated expired non-alert row in the same rollback fixture. Production behavior is correct; the test asserts ambient tenant totals beyond TP29. Returning to test-author/TDD stage to isolate the all-alert candidate scan, reproving the corrected test red on BASE before explicitly refreshing the snapshot. No production correction required.

## Fixer confirmation

F1 fixed / 0 not fixed. No production change or new regression file required: this was a test-isolation defect, corrected by the lead in the test-author stage before the refreshed freeze. Existing assertions remain and the all-alert candidate set now makes the zero-alert assertion valid; mixed-source aggregation remains covered by TP27. All 13 production files match the saved pre-correction bytes exactly.

- Original ambient-candidate reproduction: **pass** (expected old-test AssertionError reproduced); corrected TP29 with the same ambient row: **pass**. Both runs used rollback-only fixtures.
- `python -m ruff check services shared scripts tests`: **pass**.
- `python scripts/check_repository_structure.py`: **pass**.
- Owned + scheduler/base-consumer pytest: **pass**, 74 passed/no skips (4.35 s), one existing Starlette/AnyIO warning.
- Added-line repo checks: **pass**, OK.
- Frozen-test guard against explicitly refreshed tests/09-tests.sha: **pass**, OK.
- `git diff --check`: **pass**.
- Full verifier: **not run by fixer**; lead's post-correction confirmation is running separately.
- Docker/Compose/live scheduler probe/demo: **not run by fixer**; main-only post-merge checks remain with the lead. Real SMTP/Twilio not exercised.

## Result
- Findings: 0 blockers / 0 majors / 0 minors open. F1 confirmed and fixed by explicit test-author/TDD revisit; independent fixer reproduced before/after with ambient candidate, checked unchanged production, and closed it.
- Lead confirmation `scripts/verify_repository.py --coverage`: pass;1092 tests/no skips,79.79% measured coverage; Ruff lint/format, Mypy configured eight files, structure and compileall pass. One existing Starlette/AnyIO deprecation warning.
- Independent fixer quick verification:74 tests/no skips; lint, structure, added-line repo checks, frozen-test and whitespace guards pass. Corrected TP29 baseline red proof and tests-only guard pass; explicit six-file snapshot refresh recorded in decisions/progress. No source changed during correction.
- One lead correction-test command ran from main and failed `file or directory not found`; corrected worktree invocation passed (1 passed), followed by full verification above.
- Compose rebuild/health, scheduler HTTP trigger and demo: pending post-merge main checkout; real external SMTP/Twilio not run (local fakes/adapters only). Post-merge evidence will be appended before final handoff. Local checks do not establish every production behavior.
Ready: yes

## Post-merge verification
- BASE integrate/001-architecture-revamp; source9bca4c794936dc46fd2adba26909357ac6d97263; merge9f045500f470c2d06fbbe454d96ce97f443d8452 (--no-ff). Merge clean; both T13/T09 contract additions retained. No unmerged paths.
- Merged quick: Ruff lint and format(515 files), structure,74 owned/scheduler/base-consumer tests/no skips, added-line repo checks, frozen-test and whitespace guards all pass.
- Main-only `docker compose up -d --build migrate notification scheduler`: pass; migration process exits successfully, notification and scheduler healthy. Only this Compose project touched.
- Authenticated `POST /jobs/sweep_stuck_notifications/run`:200, status succeeded, downstream notification HTTP200, response {"repaired":0}. Initial probe's assertion expected `success` rather than the existing `succeeded` response value; corrected probe passed, no application change.
- `scripts/demo_call.py`:pass, every call finalized/failed and every check passed (tenant isolation, tools, transfer, artifacts, campaigns/commerce, redials and billing). Recent notification/scheduler logs have zero ERROR/traceback lines.
- No tests skipped. External production SMTP/Twilio/Vapi not run; local adapters/mocks and simulator only. Accepted SMTP thread cancellation ambiguity remains documented; local checks do not establish every production behavior.
- Shared atomic merge lock held from explicit13→09 handoff through commits, merge, quick/runtime/demo verification and merge-SHA log commit. Next handoff09→10; no pushes.
Ready: yes
