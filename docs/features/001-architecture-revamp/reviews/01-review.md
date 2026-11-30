# Review 01 — Config-first inbound

Base 56d758c · files 6 (three runtime modules, two new test files, CONTRACTS.md) · tier deep

Read every changed line and the complete changed runtime/test files, plus the cache, tenant resolver, config repositories, webhook repository, tool authorizer, owning README and matching repository rules.

## Findings

None. Blockers: 0 · majors: 0 · minors: 0.

## Checked and fine

- Spec coverage: R1-R12 are implemented; TP01-TP24 map to named tests. The four existing guards are identified in the manifest/decision record; the other twenty rows failed on BASE. No out-of-scope authorizer, dedupe, outbound or architecture-status changes.
- Correctness: tenant resolution and config selection precede the write transaction; the selected id (including fallback NULL) reaches the insert. Existing rows keep their id. An insert loser compares normalized stored/preloaded ids and reselects after the transaction only when they differ. UUID and cached-text ids compare consistently.
- Layers: orchestration stays in handlers, selection/fallback in LiveLookupHandler, SQL in existing repositories, and call/event registration in the existing transactional resolver. Existing cache, fallback, builder and outbox interfaces are reused.
- Errors and validation: unknown tenants fail before config reads or writes. Preload exceptions propagate before the write transaction; post-commit reread exceptions leave the inbox/call intact for the retry path. No added broad exception handlers or HTTP dependencies.
- Security and tenancy: cache and DB config reads receive the trusted resolved tenant. By-id queries retain tenant filters; inaccessible stored ids fall back within that tenant and leave the stored row unchanged. The new warning adds only tenant_id and agent_config_id, without caller PII.
- Data: no migration or query changes. Call creation plus call.received retain one transaction and the existing conflict/no-duplicate-event behavior. The optional resolver argument preserves DB-default selection for every unchanged caller.
- Tests: named observable assertions cover cached/uncached selection, negative cache, changed defaults, both NULL race directions, pre/post-commit failures and retry, tool authorization, tenant isolation and single call.received emission. Postgres fixtures use an outer rollback with handler savepoints; no test rows are committed to live consumers. No existing test was changed/deleted or newly disabled.
- Blast radius: all get_or_create_call callers were inspected; only assistant-request passes the new argument. Transfer/tool/status/report paths retain their existing call. HTTP response shapes and error mapping remain compatible. The appended named contract block explicitly supersedes the earlier assistant-request row.
- Repo checks: added-line repository checks and frozen-test guard both printed OK during this review.

## Verification evidence

- Direct reviewer run: `bash .claude/scripts/repo-checks.sh <WT01> 56d758c` → pass (OK).
- Direct reviewer run: `bash .claude/skills/feature-tdd/scripts/guard-paths.sh frozen <WT01> <main>/docs/features/001-architecture-revamp/tests/01-tests.sha` → pass (OK).
- Execution log `/tmp/spec01-verify-prewarm.log` inspected: unchanged `scripts/verify_repository.py --coverage` → pass, including Ruff lint, format (466 files), Mypy (the configured eight modules), structure, compileall, and 731 tests; no skipped tests; 74.74% measured coverage against the 60% floor. One upstream Starlette/AnyIO deprecation warning.
- Execution manifest/progress: owned tests 24 passed; separate unit suite 720 passed, both without skips. Earlier host cache-write interruptions and the ignored-bytecode prewarm workaround are recorded in progress.md.
- Not run during review: Docker API rebuild/health and live demo; spec schedules these from the main checkout after the merge. Passing review/static checks/tests does not prove every production behavior.

## Result

- Findings: 0 blockers, 0 majors, 0 minors; 0 open. No confirmed findings, so the fixer step was skipped as permitted by feature-review.
- Parent confirmation: `python scripts/verify_repository.py --coverage` → pass again: lint, format, Mypy (eight configured modules), structure, compileall; 731 tests passed, no skips, 74.74% coverage (154.97 s). One upstream Starlette/AnyIO deprecation warning. Log: `/tmp/spec01-review-verify.log`.
- Parent confirmation: `repo-checks.sh <WT> 56d758c` → OK; frozen-test guard → OK; `git diff --check` → pass.
- Owned suite → pass (24 tests, no skips); separate unit suite → pass (720 tests, no skips). No disputed or stalled rows.
- Development dependencies → installed by T02 in the shared venv via `uv pip install --python .venv/bin/python -r requirements-dev.txt` (venv has no pip module).
- Not run before merge: Docker API rebuild/health and `scripts/demo_call.py`; the spec explicitly schedules these from main after merge. These checks remain required and will be recorded under merge 01 in progress.md. No claim is made that static checks/unit tests establish all production behavior.

- Post-merge verification: merge `1d57efb876ec528883d1f77175de126b6b2ce631`; additive CONTRACTS conflict kept both sides. Merged Ruff/structure/24 owned tests (no skips)/repo-checks/frozen/diff checks pass. API rebuild succeeds; API and dependency healthy; full Compose inventory running with configured health checks healthy. Local simulator demo passes all checks; API runtime logs have no ERROR/Traceback. No remaining unrun T01 checks. Evidence recorded under merge 01 in progress.md.

Ready: yes
