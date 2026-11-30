# Review 04 — Consumer prepare step and masked dead letters

Base 56d758c · files 6 · tier deep

## Findings

No findings. Blockers: 0 · majors: 0 · minors: 0.

## Checked and fine

- Spec coverage: R1–R16 map to the production changes and TP01–TP25. Reviewed all changed lines and all six changed/new files in full. TP05, TP06 and TP18 intentionally pin existing behavior; the TDD decision records their baseline passes.
- Correctness: only classes overriding `prepare` use the pool pre-check. Preparation precedes the transaction, and the existing transactional claim remains authoritative after a racing pre-check. The exact prepared object reaches the handler. Legacy dispatch delegates through the default hook.
- Layers: the consumer owns common delivery/idempotency infrastructure. Relay persistence uses the same masking functions; the spec explicitly accepts masking at its repository boundary and fixes their location for wave-1 ownership.
- Errors and validation: pre-check, preparation and prepared-handler exceptions enter the existing retry/error-memory path. Handler rollback removes the claim. A failed dead-letter INSERT still attempts the masked stream copy and leaves reclaim pending.
- Security and tenancy: non-header envelope keys follow existing secret/name/text rules, while UUID segments and declared headers remain unchanged for replay. Both consumer persistence/stream and relay persistence are covered. The new infrastructure lookup uses the same `(consumer_name, event_id)` identity as the existing claim; it introduces no tenant-facing endpoint. Raw exception text and raw trace headers are explicit scope decisions, not newly claimed masking guarantees.
- Data: existing processed-event uniqueness handles duplicate/racing claims. No migration or new lookup shape requiring a new index is introduced. The pre-check releases its pool connection before preparation.
- Tests: 25 observable scenario tests cover default behavior, duplicate delivery, lost claims, rollback, provider/DB failures, reclaim exhaustion, scalar/nested masking, UUID-valued secrets/names, unparseable text, failed persistence and both replay methods. The transaction/prepare counts are explicit spec requirements. No existing tests were edited, removed or skipped.
- Blast radius: `handle_event` remains abstract with its original signature; all existing consumers inherit the default hooks. Admin replay receives parseable envelopes under original event/tenant ids. The documented replay trade-off remains: masked consumer payloads may lack usable PII, while relay replay resets the raw outbox row.
- Repo checks: `bash .claude/scripts/repo-checks.sh <worktree> 56d758c` passed with `OK`.

## Reviewer verification observations

- Owned tests plus existing replay tests: 29 passed (parent's recorded run).
- Ruff and repository structure: passed (parent's recorded run).
- Redis consumer retry integration: 2 passed (`/tmp/spec04-redis.log`).
- Full coverage verifier: still running when reviewed; log had passed Ruff lint/format and reached Mypy. Review lead must record the final result and any skipped tests before signing off.
- Runtime rebuild and demo: reserved for the main checkout after merge by the spec; not run by this reviewer.

No code fixes requested. Review lead owns final verification and the `Ready` result.

## Result

- Rows: 25/25 green (22 new behaviors proved red first; TP05/TP06/TP18 baseline compatibility guards).
- Findings: 0 blockers, 0 majors, 0 minors; 0 open. No confirmed findings, so fixer skipped per skill.
- Development dependencies: `uv pip install --python .venv/bin/python -r requirements-dev.txt` → pass; `.venv/bin/python -m pip ...` unavailable because the venv has no pip module.
- Worktree smoke `pytest tests/test_shared.py -q` → pass, 5 tests.
- Owned tests plus existing replay tests → pass, 29 tests.
- Full unit suite `pytest tests -q --ignore=tests/integration -rs` → pass, 721 tests, no skips.
- Redis retry integration `pytest tests/integration/test_redis_consumer_retries.py -q -rs` → pass, 2 tests, no skips.
- `scripts/verify_repository.py --coverage` → pass: Ruff lint/format, Mypy (only its configured 8 source files), structure, compileall, full pytest (732 passed, no skips), coverage 73.85% (60% floor). One existing Starlette/AnyIO deprecation warning.
- Verifier environment: `MYPY_CACHE_DIR=/dev/null COVERAGE_FILE=/tmp/spec04.coverage PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS='-p no:cacheprovider'`. Earlier runs were interrupted after process samples showed filesystem rename stalls in Mypy/compileall. Compiled all 467 sources and populated ignored timestamp bytecode caches by direct writes, then reran the unchanged verifier successfully. No source/test changes for this workaround.
- `bash .claude/scripts/repo-checks.sh <worktree> 56d758c` → pass (`OK`).
- Frozen-test guard using absolute `04-tests.sha` path → pass (`OK`); `git diff --check` → pass. A relative snapshot path initially failed because the guard changes directory; corrected invocation passed.
- Docker rebuild/health and `scripts/demo_call.py` were performed from the main checkout after merge; results below. Static checks and tests do not establish every production behavior.

## Post-merge verification

- Source commit: `a806622a74ee40922c980bee5ce761d52bc51767` on `feat/001-architecture-revamp-04`.
- Merge: `ed9923e3f066f3147b77fb9b25be97f28aec64f2` into `integrate/001-architecture-revamp`, with two parents (`--no-ff`).
- `docs/CONTRACTS.md` conflict resolved retaining T03, T05 and T04 sections; final merge checked free of conflict markers.
- Merged quick verify: Ruff → pass; repository structure → pass; owned plus replay tests → 29 passed, no skips.
- Main-only `docker compose up -d --build --wait --wait-timeout 180 outbox-relay call-lifecycle post-call-processor usage-metering billing notification audit-writer event-telemetry workflow-engine task-queue` → pass. `docker compose ps` confirms all ten affected services running and healthy.
- Main-only `scripts/demo_call.py` → pass: every call finalized/failed and every check passed (campaign, commerce, transfer, tenant isolation, recording, redials, billing/payment).
- Merge and final log commit serialized with shared `.git/architecture-revamp-merge.lock`, acquired after spec 05's explicit release; next handoff is spec 02. Peer changes preserved; nothing pushed.
- No skipped tests or unrun commands remain in this spec's verification list. The initial environment/cache attempts and their successful reruns are recorded above.

Ready: yes
