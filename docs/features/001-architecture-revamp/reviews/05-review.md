# Review 05 — Missing report and forwarding reconcile

Base 56d758ce77bea62e790d3e5320c2c8c30b61651e · files 17 · tier deep

Reviewed the complete changed production files, new migration and test files, every diff hunk, the authoritative main-checkout spec and 34-row manifest, and the existing finalizer, consumer deduplication and webhook/outbox contracts.

## Findings

None. Blockers: 0 · majors: 0 · minors: 0.

## Checked and fine

- Spec coverage: R1–R5 map to dispatcher selection, marker claims, the repository facade and transactional outbox. TP07–TP15 and TP32–TP34 assert forwarding timeouts, report exclusion, marker immutability, tenant identity, batch limits, concurrent locking, event payloads and metrics.
- Spec coverage: R6–R10 map to the interested-type/handler table and missing-report handler. TP01–TP02, TP16–TP21 and TP28–TP29 check finalization from locked facts, existing-duration preservation, report-wins ordering, ignored statuses, wrong/unknown calls, completed jobs and duplicate delivery.
- Spec coverage: R11–R16 map to late-report enrichment and the unchanged timely-report path. TP03–TP06, TP22–TP27 and TP30–TP31 check empty-field enrichment, populated-field preservation, conversation persistence, drift including zero/NULL/absent durations, unchanged billed duration/status, emitted event identity and no second finalization. The diff leaves `can_move_to` and `should_finalize` unchanged.
- Correctness: ended calls are absent from the failure query; missing markers preserve `updated_at` and status; lifecycle rereads duration before finalizing and applies the existing outcome rules. A saved report is checked under the call lock. Late enrichment never writes duration/status or invokes the finalizer.
- Layers: SQL stays in the owning repositories; the compatibility facade forwards to SQL; the reconciler and consumer coordinate business work; pure rules live in `report_timeout.py`; shared outbox/finalizer/deduplication infrastructure is reused.
- Errors and validation: unknown report.received calls preserve the existing ValueError/retry behavior, while unknown report.missing calls warn and return. No broad catch, new external dependency or network operation was added.
- Security and tenancy: lifecycle reads/writes filter tenant and call IDs. Cross-tenant dispatcher scanning is the specified scheduler operation; report/marker joins preserve each row's tenant, and emitted events use the returned trusted tenant. New log fields contain identifiers only.
- Data: migration 017 adds a nullable marker and the reserved tenant-first partial index with IF NOT EXISTS. The marker UPDATE selects with FOR UPDATE SKIP LOCKED and an unset-marker predicate; marker and outbox saves share one transaction. Consumer effects reuse processed_events and the call row lock.
- Tests: all 34 test-plan rows have observable assertions. PostgreSQL live-table fixtures roll back; nested consumer transactions use savepoints. TP33 uses the documented disposable-schema exception for a genuine two-connection lock test and drops it in finally. No existing tests were removed or weakened, and no skip was added to hide a failure.
- Blast radius and contracts: old exports/signatures remain compatible, the dispatcher facade exposes the new method, new event names/settings are appended in T05 blocks, and the contract/owning README describe both paths. T15's downstream reaction and T17's superseded-document cleanup remain explicitly outside this spec.
- Repo checks: added-line checks and the frozen-test guard both print OK.

## Verification evidence at review time

- Owned and related regression suite: lead-observed pass, 108 tests, no skips (`/tmp/spec05-green.log`).
- Full unit suite: pass, 730 tests, no skips (`/tmp/spec05-unit-nocache.log`); one existing Starlette/AnyIO deprecation warning.
- Ruff lint, Ruff format, selected eight-module Mypy and repository structure: pass in the coverage verifier log. This is not application-wide type safety or proof of every production behavior.
- Full coverage verifier: still running at review time; compileall is progressing slowly after cache-file rename delays. The lead must record its completed result before sign-off.
- `bash .claude/scripts/repo-checks.sh <worktree> 56d758ce77bea62e790d3e5320c2c8c30b61651e`: pass, OK.
- `bash .claude/skills/feature-tdd/scripts/guard-paths.sh frozen <worktree> <absolute 05-tests.sha>`: pass, OK.
- Compose rebuild/health and `scripts/demo_call.py`: not run by the reviewer; the spec schedules these from the main checkout after merge.

The lead owns the final result block and Ready decision after remaining verification.


## Result

Findings open: blocker 0 · major 0 · minor 0. No fixes required; fixer step skipped as prescribed when nothing is confirmed.

- Development dependencies: `python -m pip install -r requirements-dev.txt` unavailable (venv has no pip); `uv pip install --python .venv/bin/python -r requirements-dev.txt` passed.
- Worktree smoke: `pytest tests/test_shared.py -q` passed, 5 tests.
- Migration: `python -m shared.database.migrate` passed, 017 applied.
- Owned and related regression command from spec Verification: passed, 108 tests, no skips.
- `python -m ruff check services shared scripts tests`: passed.
- `python scripts/check_repository_structure.py`: passed.
- `python -m pytest tests -q --ignore=tests/integration -rs`: passed, 730 tests, no skips; one dependency deprecation warning.
- `python scripts/verify_repository.py --coverage`: passed, 741 tests, no skips, 74.45% coverage. Includes Ruff formatting, Mypy (configured eight modules only), structure, bytecode compilation and full pytest. Successful run used `MYPY_CACHE_DIR=/dev/null PYTHONPYCACHEPREFIX=/tmp/voice-agent-spec05-pycache PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-p no:cacheprovider' COVERAGE_FILE=/tmp/voice-agent-spec05.coverage` after initial attempts were interrupted at cache-file rename delays. A parallel bytecode precompile completed successfully into the same isolated cache; no source changes were needed.
- Added-line repo checks: passed, OK.
- Frozen tests: passed, OK. `git diff --check`: passed.
- Compose rebuild/health and demo: not run in the worktree (forbidden by repository contract); scheduled after merge from main as the spec requires. Final results will be logged in progress.md.

These checks and local review do not prove every production behavior. Post-call handling of the enriched event belongs to T15; report-timeout dead-letter recovery and billing-preservation decisions remain as specified.

## Merged verification

- BASE: `integrate/001-architecture-revamp`; merge `7e138c3c4e760d723e76115c6c3475251b666e60` (`--no-ff`), source `3c711c6`.
- Conflict: `docs/CONTRACTS.md` additive migration rows and appended sections; retained both T03 and T05. No unresolved conflicts.
- Merged quick checks: Ruff lint and repository structure passed; owned/related suite 108 passed, no skips.
- `docker compose up -d --build migrate call-dispatcher call-lifecycle scheduler`: passed from main. Migration container completed; dispatcher, lifecycle, scheduler and billing dependency all healthy.
- `python scripts/demo_call.py`: passed, every demo check passed. This standard smoke covers call finalization, tools, transfers, tenant isolation, storage, redial and billing; it does not inject the missing/late-report cases (those have targeted PostgreSQL tests here and T17 adds the feature-wide live probes).
- Merge serialization: held shared atomic `.git/architecture-revamp-merge.lock` from before merge through verification and this record commit; next handoff is spec04. No pushes.

Ready: yes
