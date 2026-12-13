# Review 03 — Webhook keys and per-tenant tool ids

Base 56d758c · files 10 · tier deep

## Findings

No findings. Blockers: 0; majors: 0; minors: 0.

## Checked and fine

- Spec coverage: R1–R11 are implemented; all TP01–TP23 rows map to behavioral tests. The five pre-existing regression rows and their red-stage exceptions are recorded in the manifest and decisions. Architecture-status updates remain with T17, as specified.
- Correctness: known call types map explicitly; missing, unknown, and non-string types default inbound. Status keys require a non-empty string; once-per-call keys and canonical content hashes omit the top-level timestamp. Existing stored call directions and domain-event markers retain their existing behavior.
- Layers: normalization remains pure transformation plus structured warning; SQL stays in repositories. The gateway, tenant resolver, and transfer service reuse their existing tenant-scoped reads and transactional outbox writes.
- Errors and validation: non-string types cannot trigger an unhashable-key exception; non-string or empty statuses take the hash path. No new exception swallowing or raw database-error translation was introduced.
- Security and tenancy: tool inserts conflict only within their tenant; result and transfer lookups filter by tenant. Wrong-tenant and repeated-delivery behavior are exercised. Warnings include the type and provider call id without customer fields.
- Data: migration 016 creates both tenant-first unique indexes before dropping the original global constraints, preserves rows, and can be reapplied. NULL transfer ids remain supported. Transfers retain target-less conflict handling so the one-open-transfer index is still enforced.
- Tests: all five new test files were read in full. Assertions cover returned values, persisted rows and events; none inspect mock calls. Database tests use an outer rollback and savepoints so no test outbox event is committed. Database-unavailable and busy-database skips follow the spec.
- Blast radius: callers of the changed normalizer functions, the tool gateway insert and duplicate-result path, transfer lookup and race handling, and migration constraints were inspected. Migration 016 and the changed API conflict target must deploy together, as already documented in the spec and contract.
- Repo checks: `bash .claude/scripts/repo-checks.sh .claude/worktrees/001-architecture-revamp-03 56d758c` → pass (`OK`). Frozen-test guard against main `tests/03-tests.sha` → pass (`OK`).

## Validation handoff

The reviewer did not rerun the parent's full suite. The parent owns final verification, skip reporting, runtime checks, and the Ready decision. The provided owned-test result is 42 passed with no skips. Full-verifier cache-I/O retries are pending final recording by the parent; no readiness conclusion is asserted here.

## Result

- Blockers: 0 open; majors: 0 open; minors: 0 open. No confirmed finding required a fixer.
- Spec: 23/23 rows green; 0 red/disputed/stalled.
- Owned + tenant resolver: pass (42 cases, no skips).
- Unit suite excluding integration: pass (729 cases, no skips).
- `scripts/verify_repository.py --coverage`: pass (740 cases, no skips, coverage 75.46%). Ruff lint, Ruff formatting, Mypy (8 configured modules), structure, compileall and full pytest all passed.
- Added-line repo checks, frozen tests, spec check and `git diff --check`: pass.
- Initial verifier/cache attempts were interrupted during slow atomic file renames; one unit run was interrupted by another agent's mistaken PID cancellation. Successful final verifier used MYPY_CACHE_DIR=/dev/null, PYTHONDONTWRITEBYTECODE=1 and PYTEST_ADDOPTS='-p no:cacheprovider', after prewarming ignored bytecode with direct writes. No source/check changes were needed. One existing Starlette/AnyIO deprecation warning remains.
- Docker API rebuild/health and demo: not run in the worktree, per repository contract; queued for main after merge. Live Vapi: not run (local simulator scope). Static checks and passing tests do not prove every production behavior.

## Post-merge checks

- Merge `9915eedb3f6deb9f9957d5dc4b40dd784231007c` into `integrate/001-architecture-revamp`: no conflicts, `--no-ff`; serialized under the shared merge lock.
- Merged quick verification: Ruff and structure pass; 42 owned/resolver tests pass, no skips.
- `docker compose up -d --build api`: pass; migration 016 completed and API plus embedding dependency healthy.
- `scripts/demo_call.py`: pass; every simulator check passed (tools, transfer, tenant isolation, call finalization and billing).
- Live Vapi: not run; production behavior beyond these local checks remains unproven. No tests were skipped in the completed test runs. No pushes.

Ready: yes
