# Review 10 — Provider status poll

Base 94487f1 · files 18 · tier deep

Reviewed every changed production/test line, all new files, full affected modules,
the spec R1–R19 and manifest TP01–TP37, plus provider composition, dispatcher routes,
outbox persistence and existing API marker keys.

## Findings

- **F1 · major · tests/data isolation · fixed (confirmed)** `tests/test_call_repository.py:390` — intent: make TP35's bounded oldest-first reads deterministic while retaining rollback-only fixtures. Failure: `UPDATE calls SET updated_at=now()` rewrites and row-locks every existing call of every tenant in the shared development database. Rollback prevents durable changes, but does not prevent the running webhook/lifecycle stack and other parallel tests from blocking on unrelated call rows (or this test blocking on theirs). The setup also bypasses the repository's tenant-scoped query rule. Fix: run TP35 against dedicated fixture tables/schema (or another isolated dataset) and retain both oldest-first and unchanged-row assertions; do not update pre-existing business rows. Because the original tests are frozen, record an explicit TDD harness amendment, prove the corrected test red against the original BASE, and regenerate its hash rather than silently changing frozen tests.


  → fixed in `tests/test_call_repository.py:388` (test: `tests/test_call_repository.py::test_t10_tp35_candidates_oldest_first`). TP35 now creates UUID-named private tables with `LIKE public... INCLUDING DEFAULTS INCLUDING CONSTRAINTS` and selects them using `SET LOCAL search_path`; the fixture transaction rolls back both schema and rows. Removed the unscoped live-table UPDATE, retaining every ordering and unchanged-row assertion. Explicit TDD harness amendment: copied the corrected test into archived BASE `94487f1` at `/tmp/t10-baseline`; it fails with the missing `find_calls_missing_webhooks` symbol, and passes against the implementation (1 passed, no skips). Parent will regenerate the frozen snapshot and record the amendment. Also corrected the reconciliation test module docstring to describe mixed fake/Postgres requirements; no assertion changed.

  Fixer quick verification: Ruff lint → pass; Ruff format check for both changed tests → pass; repository structure → pass; owned/regression suite → 71 passed, zero skipped (13.05 s); diff whitespace → pass. One existing Starlette/AnyIO deprecation warning. Full verification and readiness remain for parent confirmation.

## Checked and fine

- Spec coverage: R1–R19 implemented, all 37 TP rows have scenario tests. No migration or unrelated runtime behavior added.
- Correctness: candidate reads precede sequential bounded polls; no provider I/O inside application transactions; alternating lists preserve report slots; per-call actions re-check eligibility and tenant; active touches only update timestamps on matching status; provider-ended markers and events share a transaction; API marker races and outbox rollback covered.
- Layers: fixed shared SQL fragments in the owning repository, transport validation in provider adapters/shared parser, decisions and outbox composition in reconciliation; compatibility facade retained.
- Errors/validation: 404 means unknown, malformed/other HTTP responses and deadline/transport errors become the typed unavailable error; unexpected exceptions and database failures propagate. Explicit 5 s total and HTTP phase limits in both providers.
- Security/tenancy: per-call mutation predicates include tenant_id; tenant mismatch cases cover fail/mark/marker/touch; Bearer key used only in Vapi request headers; no new logs expose secrets or caller PII. Simulator endpoint follows the existing local simulator boundary.
- Data/idempotency: no migration changes; API-compatible global inbox key makes duplicate end emission a no-op; row locking uses SKIP LOCKED for fail/mark/end; lifecycle remains the writer of live/end/final call status.
- Tests: provider boundary/error/deadline tests use local transports; direct Postgres scenarios roll back writes; concurrent marker test uses a disposable schema; original T05 tests explicitly exercise flag-off compatibility. TP35 isolation is the exception recorded as F1.
- Blast radius: both concrete VoiceProvider subclasses implement the new abstract method; factory signatures remain compatible, optional transport is threaded through existing requests; existing simulator list endpoint preserved; settings/env/contracts updated in named blocks.
- Repo checks: `bash .claude/scripts/repo-checks.sh <worktree> 94487f1` → OK; `git diff --check 94487f1` → pass.

## Verification evidence

- Parent-owned/regression run: 71 passed, zero skipped.
- Parent unit suite: 1075 passed, zero skipped.
- Read completed `/tmp/t10-verify.log`: full `scripts/verify_repository.py --coverage` passed, 1086 passed, zero skipped, measured overall coverage 79.34%; Ruff lint/format, Mypy's configured eight modules, structure and compilation passed.
- Docker rebuild/health and demo: not run by this reviewer; the spec requires them from the main checkout after the serialized merge.
- Live Vapi: not exercised; local transports verify adapter behavior without external calls. Static checks and passing tests do not prove every production behavior.

Initial findings: 0 blockers / 1 major / 0 minors. No production correctness defect found in the reviewed change.

Parent confirmation: F1 reproduced by inspecting the unscoped setup UPDATE at test_call_repository.py:390. Correction is a documented TDD harness revisit, preserving all behavior assertions; readiness remains no until corrected and reverified.


## Result

- Rows: 37/37 green; zero red, disputed or stalled.
- Findings: 0 blockers open; 0 majors open (F1 confirmed and fixed); 0 minors open.
- Parent inspected the fixture/schema changes and unchanged assertions. Corrected TP35 reproved red on archived BASE and green on implementation. Explicit setup-only TP31/TP35 amendments recorded in decisions/progress; frozen hashes regenerated and checked.
- Review-fixer quick: Ruff lint/format, structure, whitespace, owned/regressions → pass (71 tests, no skips).
- Parent confirmation `scripts/verify_repository.py --coverage` → pass: lint, format (513 files), Mypy (eight configured modules), structure, compileall, 1086 tests passed/no skips in 48.48 s; measured coverage 79.34%.
- Standalone unit suite → pass (1075 tests/no skips, before fixture-only F1 correction); full post-fix verifier includes all those tests.
- Added-line repo checks, frozen tests and whitespace → pass.
- Runtime Compose rebuild/health and demo → not run yet; required main-only checks will run after serialized merge. Real Vapi → not run (local transport/simulator scope).
- No static/unit check establishes every production behavior. No push.

## Post-merge confirmation

- Source 5916d7a; evidence 2ebf0cf; --no-ff merge 1641ca4433b90ee524475a5ad67a3ffbc4918e61 into BASE integrate/001-architecture-revamp.
- Exclusive atomic .git/architecture-revamp-merge.lock acquired after explicit09→10 handoff and held through commits, conflict resolution, checks, runtime and final SHA-log commit; next handoff11.
- Conflicts in .env.example, shared/config.py, docs/CONTRACTS.md: retained all BASE additions and complete T10 blocks. No unmerged paths. Initial merged format check flagged an extra blank line in shared/config.py; removed it and reran quick checks successfully.
- Merged Ruff lint/format (521 files), structure, 71 owned/regression tests/no skips, added-line checks, frozen hashes and whitespace → pass.
- Main `docker compose up -d --build call-dispatcher voice-simulator scheduler` → pass; migrate completed, dispatcher/simulator/scheduler and dependent billing healthy. Only this Compose project touched.
- Main `scripts/demo_call.py` → pass: every check, including tenant isolation, synchronous tools, transfer, finalization, artifacts and billing.
- Deployed simulator status probe → pass: known200/unknown404 and exact response keys. Initial ad hoc probe import typo corrected to DEFAULT_TENANT_ID before rerun; no source change.
- Rebuilt-service logs since runtime start → zero ERROR/traceback lines.
- Full premerge/post-fix verifier →1086 passed/no skips,79.34% coverage. Real Vapi not run; local simulation and tests do not prove every production behavior. No pushes.

Ready: yes
