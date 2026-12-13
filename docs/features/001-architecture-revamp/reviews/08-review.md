# Review 08 — Agent config providers and simulator shape

Base 56d758c · files 16 (8 modified, 8 new) · tier standard

## Findings

None. Blockers: 0 · majors: 0 · minors: 0.

## Checked and fine

- Spec coverage: R1–R13 are implemented; all 26 TP rows are mapped in the manifest. Provider creation, independent and combined updates, null/no-op updates, old history, wrong tenant, viewer authorization and invalid/case/whitespace values have behavioral assertions. The three edge-case additions remain within R3/R4/R11.
- Correctness: both provider fields travel through schema → repository → version snapshot → existing transactional event machinery. No-op detection includes both fields. Builder defaults missing/null/empty values and preserves stored custom values; simulator accepts only the fixed articles-list shape and returns the first dictionary, including an empty dictionary.
- Layers: validation stays in Pydantic schemas; repositories contain parameterized SQL; the existing service owns locking, version increments and the outbox transaction. Shared voice code does not import a service. Routes need no new logic.
- Errors and validation: create requires strings, update allows null as an ignored field, allow-lists use exact case-sensitive matching, and invalid provider inputs return 422 before writes. Model/voice compatibility validation remains explicitly out of scope and is covered by the manual checklist instructions.
- Security and tenancy: existing require_writer remains effective (viewer tests use the real dependency); GET, PUT and history reads preserve 404 for another tenant. Provider SQL updates filter by tenant_id and id; snapshots originate from tenant-scoped rows. No credentials or new external calls were added.
- Data: migration 018 is additive, uses IF NOT EXISTS, keeps historical provider columns nullable, preserves existing configuration values and is repeatable. Repository tests run on a pooled connection inside an outer transaction that always rolls back; migration defaults, snapshots, updates and tenant isolation are asserted against PostgreSQL.
- Tests: seven new files exercise caller-visible payloads, HTTP statuses, stored rows/history and outbox events; no original tests are modified or deleted and no mock-call assertions were added. Existing behavior is explicitly recorded as regression guards in decisions.md rather than represented as new red failures.
- Blast radius: inbound/cache and dispatcher paths load SELECT *; shared build_assistant signature and tool exports remain unchanged. New request defaults preserve existing callers. Version response providers are nullable for historical rows. README section numbering remains unchanged; the manual checklist explains provider field/env distinctions and provider/model matching. Q1 provider references are recorded in decisions.md.
- Repo checks: `bash .claude/scripts/repo-checks.sh . 56d758c` → OK, independently rerun in the worktree. All added and changed files were inspected, including the new migration and tests.

## Verification evidence reviewed

- Owned tests plus relevant regressions: 72 passed, no skips (`/tmp/spec08-green.log`).
- Standalone unit suite: 749 passed, no skips (`/tmp/spec08-unit-nocache.log`).
- Full verifier --coverage: 760 passed, no skipped tests; 74.26% total coverage (`/tmp/spec08-execute-final.log`). It also passes lint, formatting, the configured eight-module Mypy scope, structure and compilation. This does not establish application-wide type safety or every production behavior.
- Initial cache-writing verification attempts were interrupted after host rename stalls were diagnosed; the final run disables optional Mypy/pytest/import cache writes and uses valid prewarmed bytecode caches. No source or test behavior was changed by that workaround.
- Docker rebuild and demo remain post-merge checks from the main checkout by the worktree contract; the real Vapi speech/model checklist is manual and has not been run.

The review lead must append the final Result and Ready status after confirmation checks.

## Result

Findings open: 0 blockers · 0 majors · 0 minors. No confirmed findings required a fixer.
Rows: 26/26 green; frozen original tests preserved.

- Development dependencies: uv pip install --python .venv/bin/python -r requirements-dev.txt → pass (venv has no pip module).
- Ruff lint / format, repository structure and compileall → pass.
- Mypy → pass for the eight configured modules only.
- Owned and directly related tests → 72 passed, no skips.
- Standalone unit suite → 749 passed, no skips.
- Full verifier --coverage → pass; 760 passed, no skipped tests; 74.26% coverage.
- Independent review confirmation verifier --coverage → pass; 760 passed, no skipped tests; 74.26% coverage (236.84 s).
- Added-line repo checks / frozen tests / diff whitespace → pass.
- Initial cache-writing runs → interrupted for diagnosed host cache rename stalls; successful retries and bytecode preparation described above. One upstream Starlette/anyio deprecation warning remains.
- Docker rebuild + demo → not run in the worktree, scheduled after the serialized BASE merge.
- Manual real-Vapi speech/model/voice checklist → not run; requires a real phone call and provider credentials. The requested checklist is present in README §5.

Static checks and tests cover the asserted paths; they do not prove every production behavior.

## Post-merge verification

Merge: `5d8f0a92686b8228e0dd4c4e3d271c9bc8782b36` into `integrate/001-architecture-revamp` (`--no-ff`), source `76ba8ba`.
The exclusive merge lock was acquired after spec 01's explicit handoff.
CONTRACTS.md was the only conflict; both sides and every existing BASE line were kept.
Merged quick verification passed: lint, structure, repository guards, frozen hashes,
and 72 owned/regression tests, no skips. Docker rebuilt api, call-dispatcher and
voice-simulator; migration 018 applied and all health-enabled project services are healthy.
The live demo passed every check; rebuilt-service logs contain no ERROR/traceback.
The real-Vapi speech/model/voice checklist remains manual and was not run.

Ready: yes
