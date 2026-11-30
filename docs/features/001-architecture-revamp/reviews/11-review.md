# Review 11 — Post-call event split

Base 94487f1 · files 26 (including additions and deletions) · tier deep

## Findings

None. Blockers: 0 · majors: 0 · minors: 0.

## Checked and fine

- Spec coverage: R1–R20 are implemented, including the three independent follow-up events, migration 020, shared CRM selection, missing identifiers, analyzer failures, and unchanged live transfer heads-up. TP01–TP42 have scenario assertions; TP38–TP42 cover the edge-case additions.
- Correctness: `call.finalized` only locks/reads and emits follow-ups. Artifact preparation checks current DB facts and existing rows before uploads; registration emits only for newly inserted rows. Analysis rechecks `post_processed_at` under the lock and rereads current tools/customer facts before callbacks and notifications. CRM uses DB contact/store data and payload conclusions; provider outages propagate without undoing completed analysis.
- Transaction boundaries: provider calls occur only in step `prepare` methods. Both consumer tables point to the intended step methods, and T04 `BaseEventConsumer._handle_once` runs preparation before its transaction. Its existing TP08/TP09/TP11/TP12 tests cover transaction-free preparation, duplicate short-circuiting, preparation failure and retry after handler rollback. T11's Postgres fixtures intentionally use an outer rollback transaction; they are not presented as direct proof of absence of a production transaction during provider I/O.
- Layers: SQL stays in the repository and shared scheduling/store-lookup infrastructure. Payload construction is pure; consumer composition uses existing provider factories and the shared prepare seam. `shared` gains event constants only and does not import a service.
- Errors and validation: unknown/wrong-tenant calls fail before external I/O; storage/download failures retain the specified log-and-continue semantics; CRM/analyzer errors remain retryable through the shared consumer. Prepared-result type checks reject an incorrect adapter result.
- Security and tenancy: new reads and marker writes filter by tenant and call; joins match tenant IDs; store IDs come from trusted tenant integrations. Follow-ups retain tenant/call/correlation/causation identity. New logging excludes contact details.
- Data and idempotency: migration is additive, nullable and guarded by `IF NOT EXISTS`. Event claims, locked analysis marker, unique artifact rows, CRM sync marker and provider call-id idempotency cover replay/rollback. The accepted concurrent-artifact overwrite tradeoff remains as specified by E21.
- Tests: row/outbox/object/metric assertions cover happy paths, tenant rejection, duplicate delivery, provider failures, DB failure after CRM success, stale payloads and changed facts. Counting fakes are confined to the documented exception. The deleted CRM package tests are replaced by the already merged shared CRM tests, as explicitly required by the spec; no test is deleted to conceal a failure.
- Blast radius: runtime/test imports were searched from the worktree; no remaining source caller uses the removed CRM package, old processor entry point or old archiver entry points. The sole `call.post_processed` consumer reads the unchanged resolution field. README and append-only contract block describe the split; the spec assigns remaining stale cross-repository documentation to T17.
- Repo checks: reviewer ran `git diff --check` and `bash .claude/scripts/repo-checks.sh <worktree> 94487f1`; both pass (`OK` for the added-line checks).

## Verification evidence and limits

Lead reported the completed full verifier: 1078 tests passed, no skips, 79.22% measured coverage; standalone unit suite: 1067 passed, no skips; owned/related tests: 140 passed. Ruff lint/format, eight configured Mypy modules, structure and compilation passed. The lead will append confirmation commands and the readiness decision.

No source changes were made by this reviewer. Storage-provider deadlines, best-effort archive failure semantics and external/live-provider behavior retain the spec's accepted limits. Docker rebuild/health and demo are reserved for the main checkout after the serialized merge. Static checks and passing tests do not prove every production behavior.

## Result

Findings: 0 blockers / 0 majors / 0 minors open. No confirmed findings required a fixer.
Rows: 42 green / 42 total; 0 red, disputed or stalled.

- Development dependencies installed with uv pip → pass.
- Migration `python -m shared.database.migrate` → pass (020 applied).
- Owned and related pytest → pass: 140 passed, no skips.
- `python -m ruff check services shared scripts tests` → pass.
- `python -m ruff format --check services shared scripts tests` → pass (508 files).
- `python -m mypy` → pass, configured eight modules only.
- `python scripts/check_repository_structure.py` → pass.
- `python -m compileall -q services shared scripts tests` → pass.
- `python -m pytest tests -q --ignore=tests/integration` → pass: 1067 passed, no skips.
- Post-review `python scripts/verify_repository.py --coverage` → pass: 1078 passed, no skips; measured coverage 79.22% (60% gate).
- Added-line repo checks, frozen-test hashes and diff whitespace → pass.
- Docker rebuild/Compose health/demo → not run in worktree; required after merge from main checkout only.

Verification used the shared venv from the worktree root, PYTHONDONTWRITEBYTECODE=1,
MYPY_CACHE_DIR=/dev/null, pytest cache disabled, and /tmp/t11-review.coverage.
One existing Starlette/AnyIO deprecation warning. No live external CRM/Vapi call;
local providers and MockTransport exercise integration contracts. These checks do
not establish every production behavior. Merge remains gated by the shared queue/lock.

## Merged verification

Merged --no-ff into BASE integrate/001-architecture-revamp at
fb3e5c1a5853492de20254149977b2c5bd75a24e (source 354012b78d767deb184614c150d5f40e6c7a0dcb).
Only conflict: docs/CONTRACTS.md; complete BASE content retained and complete T11
block appended. No conflict markers or unmerged paths remain.

- Merged quick lint/format (522 files), structure, added-line repo checks, frozen-test hashes and whitespace → pass.
- Merged owned/related tests → pass: 140 passed, no skips.
- Main `docker compose up -d --build migrate post-call-processor` → pass; migration service completed and worker healthy; every Compose service with health checks healthy.
- Main `python scripts/demo_call.py` → pass: every two-tenant call, transfer, campaign, commerce, tenant-isolation, recording, no-answer-redial and billing check passed.
- Read-only live probe → pass: 12 analysis requests, 9 artifact requests, 12 CRM requests, 12 post-processed events and 18 stored-artifact events since rebuild; 12 processed markers, 10 successful CRM sync markers. CRM False cases correctly need no success marker.
- Post-call logs since rebuild → pass: zero ERROR/traceback lines.
- Jaeger trace → pass: observed the analysis/CRM/post-processed spans across 13 services, including lifecycle, relay, post-call, notification, usage and audit.

The shared atomic merge lock was held through evidence commit, merge, all merged
checks/runtime checks, and the merge-SHA log commit. External Vapi/production CRM
behavior remains outside this local verification; no tests were skipped. No pushes.

Ready: yes
