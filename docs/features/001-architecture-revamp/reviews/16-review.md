# Review 16 — Stuck-job reset cap

Base b94820ea1eb315208994f2dbf3ad2fe150ec3d02 · files 11 · tier deep

## Findings

None. 0 blockers / 0 majors / 0 minors.

## Checked and fine

- Spec coverage: R1–R12 implemented; all TP01–TP20 have scenario tests in the manifest. Lifetime count and default-three cap allow three resets, with give-up on the next detection; zero/negative caps give up immediately.
- Correctness: bounded oldest-first claimed-job selection uses SKIP LOCKED; the reset rechecks status; give-up preserves the recovery count and reuses mark_job_failed with call_id/key None. An undialed call emits call.failed only when its guarded RETURNING update actually changes it. IDs and correlation fields are serialized consistently.
- Layers: recovery decisions and orchestration stay in reconciliation.py; parameterized SQL and row conversion stay in the focused repository; the established facade forwards without opening transactions. Shared settings, DispatchEvents and outbox persistence are reused.
- Errors and validation: no new exception swallowing. One recovery transaction contains all job/call changes and events. TP14 tests mid-batch failure; TP17 raises after the call becomes failed and proves call/job/outbox rollback with unchanged metrics. Metrics increment after transaction exit.
- Security and tenancy: candidate scanning is the explicitly required cross-tenant operation; every mutation filters by the selected trusted tenant. Wrong-tenant reset and call failure are covered. Internal route authorization remains unchanged. No PII or secrets added to logs/events.
- Data: migration022 is additive, guarded and matches the specified non-null/default/nonnegative column contract; no applied migration edited. Row locks serialize recovery runs, and a second successful recovery without reclaiming changes nothing. The claimed-at scan retains the existing query family; no external I/O runs in the transaction.
- Tests: existing tests preserved. Added tests assert SQL guards, database state, event payloads, counts and typed database failures; private temporary LIKE-public tables isolate new cross-tenant recovery scans from running-stack data, and the outer transaction rolls back every fixture. No new skip/deletion introduced.
- Blast radius: removed reset_stuck_claimed_jobs has no remaining runtime caller; facade and caller use the new operations. Task-queue rejects the stored give-up event and accepts the stored reset event. T05/T10 reconcile_calls behavior is unchanged. Contracts, environment example and owning README explain the new setting and event addition.
- Scope: slow-versus-dead dispatcher race and the dial-path unconditional call.failed remain documented spec Q4/Q7 exclusions for T17; this change does not claim those hazards are solved.
- Repo checks: added-line checks, frozen test hashes and whitespace guard independently passed.

## Independent verification

- Owned/related pytest (call-job repository, reconciliation, facade, task queue, dispatch flow): pass, 69 passed / zero skipped (4.87 s).
- `bash .claude/scripts/repo-checks.sh . b94820ea1eb315208994f2dbf3ad2fe150ec3d02`: pass, OK.
- Frozen three-file test snapshot: pass, OK.
- `git diff --check`: pass.
- Execution logs inspected: full verifier passed 1246 tests / zero skipped, 81.65% coverage; standalone unit suite passed 1235 / zero skipped. These are execution-stage results; the lead performs the confirmation run.
- Compose rebuild/health and demo: not run by reviewer because worktrees must not run Compose; required main-checkout work after merge. Real Vapi not exercised. Local tests and static checks do not establish every production behavior.

Lead confirmation and readiness sign-off pending.

## Result

- 20/20 rows green; 0 red, disputed or stalled.
- Findings: 0 blockers / 0 majors / 0 minors, 0 open. No fixer required.
- Lead confirmation `scripts/verify_repository.py --coverage`: pass,1246 tests/no skips,81.65% coverage; Ruff lint/format, Mypy (eight configured modules only), repository structure and compileall all pass. Existing Starlette/AnyIO deprecation warning only.
- Standalone unit suite: pass,1235 tests/no skips; owned/related suite: pass,69 tests/no skips, independently repeated by reviewer.
- Added-line repo-checks: pass; frozen three-file snapshot: pass; whitespace: pass.
- Migration runner: pass,022 applied. Development requirements: pass via uv pip (venv lacks pip). Smoke: pass,5 tests.
- Docker dispatcher rebuild/health and simulator demo: not run in the worktree, required after merge from main. Real Vapi not run. Local/static/unit checks do not establish every production behavior; spec Q4/Q7 remain documented exclusions.

Post-merge confirmation: merge a0257a7aaf22d4edd7029f7896eddc2d54db06e7; additive .env.example/CONTRACTS conflicts kept both sides. Merged lint/format532/structure/repo/frozen/whitespace pass;69 owned tests/no skips. Main dispatcher rebuild/migrate completed; all health-checked services healthy; configured cap3 and migration022 confirmed in container; recent dispatcher errors0. Simulator demo exit0, every check passed. Real Vapi not run; local checks do not prove every production behavior.

Ready: yes
