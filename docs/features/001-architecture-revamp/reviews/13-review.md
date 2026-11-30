# Review 13 — Retention deletes stored objects

Base 94487f114730bd66ad39a7419bcc1226564533be · files 4 · tier standard

## Findings

None. 0 blockers / 0 majors / 0 minors.

## Checked and fine

- Spec coverage: R1–R12 implemented; TP01–TP27 map to behavioral assertions. The job registry, metrics definitions, provider interfaces and other specs' source remain untouched.
- Correctness: objects precede rows; a failed object delete keeps its row; missing objects complete cleanup; row-delete errors propagate and are retryable; cancellation propagates. A successful storage delete resets the streak; guarded keys neither increment nor reset it. A cutoff skips later tenants' artifact work while bookkeeping continues.
- Layers: parameterized artifact SQL stays in the scheduler repository; sequencing, deadline, guard and accounting stay in the job; the existing StorageProvider factory and injected interface are reused.
- Errors and validation: only the storage operation has the spec-authorized broad job-boundary catch, with warning and persisted failure counts. Provider configuration fails before deletion. No database exception is swallowed and no transaction spans storage I/O.
- Security and tenancy: selects/deletes filter tenant_id; row deletes also match id and storage_key; foreign-tenant keys are rejected before storage. Warning fields contain ids and exception class names, excluding storage keys, exception messages and traceback data.
- Data: oldest-first selection uses created_at then id and a per-tenant limit; existing tenant/created_at index applies; actual DELETE 1 alone contributes to counts. Repeat object deletes follow the provider's idempotency contract. No migration required.
- Tests: state, return values, logs, cancellation and metric deltas are asserted; Postgres fixtures roll back and skip only for unavailable/busy development infrastructure. No existing tests deleted, weakened or skipped. Ordering and no-transaction behavior, database-failure recovery, SQL cutoff/tie cases and run-wide cutoff effects are covered.
- Blast radius: the removed row-only export has no remaining caller; registry construction retains its no-argument constructor and stays lazy. The added contract line preserves existing content.
- Repo checks: added-line checks print OK; git diff --check passes.

## Review verification

- Independently reran `python -m pytest tests/test_retention_cleanup.py tests/test_scheduler_registry.py -q -rs -p no:cacheprovider`: pass, 41 tests, no skips (2.05 s).
- Independently reran `bash .claude/scripts/repo-checks.sh <WT13> 94487f114730bd66ad39a7419bcc1226564533be`: pass, OK.
- Inspected execution full-verifier log: pass, 1080 tests/no skips, 79.15% measured coverage; lint, formatting, configured eight-file Mypy, structure and compilation passed. One existing Starlette/AnyIO deprecation warning.
- Docker scheduler rebuild/health, authenticated job trigger/history and SeaweedFS missing-object check: not run in the worktree; explicitly required after merge from the main checkout by the spec.
- Demo call: not run; no live-path change, per spec.

The explicit Contracts default makes the failure streak local to a helper call/tenant; any aborted helper stops artifact cleanup for the rest of the run. This is the recorded interpretation of R12. Accepted re-upload races, historical orphans, finite batch throughput and provider worker-thread completion after timeout remain the spec's documented limits. Passing checks do not prove every production behavior.

## Result

- Findings: 0 blockers / 0 majors / 0 minors open. No confirmed findings; fixer step skipped as directed by feature-review when nothing is confirmed.
- `python -m pytest tests/test_retention_cleanup.py tests/test_scheduler_registry.py -q` → pass, 41 tests/no skips (independently repeated by reviewer).
- `python -m pytest tests -q --ignore=tests/integration` → pass, 1069 tests/no skips.
- `python scripts/verify_repository.py --coverage` → pass after review: 1080 tests/no skips, 79.15% overall measured coverage; Ruff lint/format, eight configured Mypy modules, structure and compileall pass. One existing Starlette/AnyIO deprecation warning.
- Added-line repo checks, frozen-test checksum guard, spec checker and diff whitespace → pass (OK).
- Development dependencies installed via `uv pip install --python .venv/bin/python -r requirements-dev.txt` → pass.
- Docker scheduler rebuild/health, authenticated POST/GET jobs and real SeaweedFS present/missing-object checks → not run before merge: spec explicitly schedules them from main after merge. They remain required post-merge validation.
- `scripts/demo_call.py` → not run: no live-path change, explicitly excluded by this spec.

## Post-merge verification

Merged --no-ff into BASE integrate/001-architecture-revamp at f67ee53989a7888e754ba3a093ee14b32f222929; no conflicts or unmerged paths.

- Merged quick verification: Ruff lint, repository structure, 41 owned+scheduler tests/no skips, added-line repo checks, frozen tests and whitespace checks → pass.
- `docker compose up -d --build --no-deps scheduler` from main → pass; targeted scheduler rebuild with existing dependencies running. `docker compose ps scheduler` → running, healthy.
- Authenticated `POST /jobs/retention_cleanup/run` and `GET /jobs` against the rebuilt scheduler → pass using real SeaweedFS/S3 and an isolated synthetic tenant. One expired object's bytes were deleted beforehand; another expired object's bytes were present. The job removed both expired rows, removed the present expired object, preserved the fresh row/object, and returned objects_failed=0 / cleanup_aborted=false. The history endpoint contained the same run and counters.
- Synthetic tenant/calls/artifacts and storage objects cleaned up after the runtime check → pass.
- Demo call → not run: no live-path change, per this spec. No tests skipped. These checks establish the exercised local paths, not every production behavior.

Ready: yes
