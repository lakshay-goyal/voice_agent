# Review 02 — Startup secret guard

Base 56d758ce77bea62e790d3e5320c2c8c30b61651e · files 9 · tier deep

Reviewed the complete contents of all changed runtime and test files, the appended contract and environment example, and the authoritative main-checkout spec and manifest (TP01–TP14).

## Findings

None. Blockers: 0 · majors: 0 · minors: 0.

## Checked and fine

- Spec coverage: R1–R8 map to the declared `app_env`, pure guard, worker startup call, API lifespan call and environment example. TP01–TP14 cover defaults, all six placeholders, case folding, empty secrets, skip/enforced environments, names without values, optional fields, supplied-object semantics, and startup ordering.
- Correctness: declaration-order traversal reports each matching string field once. Environment normalization happens only for the skip comparison; all other environment strings enforce the guard. Both allowed paths return `None`.
- Layers: policy stays in `shared/security/secret_guard.py`; composition roots invoke it. No service imports enter shared code and no persistence or HTTP concerns enter the guard.
- Errors and validation: the feature-specific error subclasses `RuntimeError` and propagates through `_main` / `run_worker` and API lifespan. No startup exception is swallowed.
- Security and tenancy: refusal includes only the environment and field names. Placeholder values are excluded. The guard reads the supplied Settings object, never the process environment. There are no tenant-facing entry points or SQL changes requiring a wrong-tenant case.
- Data: no migration, query, event, transaction or idempotency contract changes.
- Tests: each test-plan row has a named behavior test. Typed refusal, free-port rebinding and an empty built-worker list establish startup refusal; the throwing tracing seam establishes that worker tracing cannot begin first. Existing tests remain frozen; no test is deleted or skipped.
- Blast radius: `Settings.app_env` is additive with the local default. Worker validation immediately follows logging and precedes tracing, metrics, database, event bus and construction. API validation runs in lifespan before database construction, leaving import-time app creation compatible with existing callers. Twin services and migrations remain outside the explicit spec scope.
- Repo checks: added-line repository checks and diff whitespace checks passed in this review.

## Verification status at reviewer handoff

- Parent evidence: owned tests 14 passed; unit-only suite 710 passed with no skips; lint, format, the eight configured Mypy modules and architecture checks passed.
- Independent reviewer commands: added-line repository checks and `git diff --check` passed. Owned-suite rerun passed: 14 passed, no skips, one existing Starlette/AnyIO deprecation warning; frozen-snapshot check passed (`OK`).
- Exact full coverage verifier remains pending in the parent during slow filesystem cache writes. Main-checkout Docker rebuild / health verification is a post-merge check and has not run in this worktree.
- No readiness decision is made in this handoff. The review lead must append final verification outcomes and the Result block before merging.

## Result

- Findings: 0 blockers open · 0 majors open · 0 minors open. No confirmed findings; fixer stage skipped as instructed.
- Rows: 14/14 green · 0 red · 0 disputed · 0 stalled.
- Development requirements: pass via `uv pip install --python .venv/bin/python -r requirements-dev.txt`; venv has no pip module.
- Spec checker and worktree smoke: pass (5 smoke tests).
- Owned tests: pass (14); independent reviewer rerun: pass (14); unit-only suite: pass (710). No tests skipped.
- `python scripts/verify_repository.py --coverage`: pass in execution and again in review confirmation. Ruff lint, Ruff format (468 files), Mypy (8 configured modules), architecture scanner, compileall and full tests all pass; 721 passed, zero skipped, 73.57% measured coverage. One pre-existing Starlette/AnyIO deprecation warning.
- `bash .claude/scripts/repo-checks.sh <worktree> 56d758c`: pass (`OK`); frozen tests: pass (`OK`); `git diff --check`: pass. Reviewer independently confirmed these guards.
- Infrastructure retries: earlier attempts interrupted during filesystem cache writes, never represented as passing. Prepopulated 468 ignored bytecode caches from source, then reran the unchanged verifier with `MYPY_CACHE_DIR=/dev/null PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-p no:cacheprovider'` and a `/tmp` coverage file. No source/test edits made by cache preparation.
- Main-checkout service rebuild, health and demo: not run in the worktree; queued for the explicitly required post-merge validation. These checks and unit/static results do not establish every production behavior.

## Post-merge verification

- Merged source commit `55a9fcd` with `--no-ff` into `integrate/001-architecture-revamp`: `beeb0bd6899ccae5f7b74cfcf9cd7e266fa4ffb3`. Conflicts in `.env.example`, `shared/config.py` and `docs/CONTRACTS.md` retained both sides, including T03/T05/T04 contract blocks.
- Merged quick verification: Ruff lint and formatting (481 files), structure, 14 owned tests (zero skips), added-line repository checks, frozen-test guard and whitespace checks all pass.
- Main-only `docker compose up -d --build --wait --wait-timeout 180` for all 13 guarded services: pass; every targeted service running and healthy.
- Real container refusal probes: worker exits 1 and API exits 3 for production plus a forced placeholder. Both report `InsecureSettingsError` and `admin_api_key`, omit the placeholder value and refuse before the intentionally unreachable database. Expected nonzero exits are passing negative tests.
- `python scripts/demo_call.py`: pass, every demo check passed (tenant isolation, synchronous tools, transfer, campaign, commerce-triggered call, recording storage, redials and billing/payment).
- Shared merge lock held through source/docs commits, merge, verification, runtime checks and merge-SHA log commit. Peer working-tree edits preserved. No push. All required checks completed; zero skipped tests. Simulator evidence does not prove real-provider production behavior.

Ready: yes
