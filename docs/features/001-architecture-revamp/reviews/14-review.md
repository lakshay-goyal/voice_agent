# Review 14 — LLM call analyzer

Base b94820ea1eb315208994f2dbf3ad2fe150ec3d02 · files 9 · tier deep

Reviewed the whole contents of every changed production/test file, including the three untracked files, against the spec, manifest, repository rules and analysis/consumer/provider callers. No production or test files changed during review.

## Findings

- **F1 · blocker · correctness · confirmed** `services/post_call_processor/analysis/llm_analyzer.py:168` — intent: R7 permits keyword fallback on the analyzer deadline; R11 requires other errors to propagate so the consumer can retry/dead-letter unexpected failures. Failure: a client immediately raising `TimeoutError("client bug")` is caught by the same branch as the analyzer's own 45-second deadline, producing a successful keyword result and `fallback_unavailable` instead of propagating. Reproduced with `FakeLlmClient(fail_with=TimeoutError("client bug"))`; the call completes immediately with `CallAnalysis` and a fallback warning. The live Anthropic adapter already translates its own provider timeouts to `LlmUnavailableError`, so a raw timeout need not be treated as provider unavailability. Fix: bind the timeout context and distinguish its actual expiry (for example, `deadline.expired()`) from an unrelated `TimeoutError`; re-raise the latter. Add a regression test asserting propagation and no fallback warning/metric, retaining the existing real deadline test.

  → fixed in `services/post_call_processor/analysis/llm_analyzer.py:165` (test: `tests/test_post_call_llm_analyzer_regressions.py::test_unexpected_client_timeout_propagates_without_counting_provider_failure`). The regression first failed with DID NOT RAISE, then passed after checking the timeout context’s actual expiry; the original deadline-fallback test remains green.

- **F2 · major · correctness · confirmed** `services/post_call_processor/analysis/llm_analyzer.py:100` — intent: R4/TP03 cap joined retained transcript text at 12 000 characters, excluding the omission-marker line. Failure: both head and tail can independently fill 6 000 characters, then joining retained head and tail adds one more newline. Reproduced through public `build_analysis_prompt`: use 12 customer lines per side (content lengths 490, then eleven lines of 489), a middle customer line between the sides, and the default cap. Each side's labelled joined length is exactly 6 000; output has one omitted line, but joining its retained lines after removing the marker has length 12 001. Fix: account for the separator joining retained head/tail when allocating the total budget, retaining whole lines and an accurate omitted count. Add a regression test using exactly filled halves rather than only a whole-input cap boundary.

  → fixed in `services/post_call_processor/analysis/llm_analyzer.py:109` (test: `tests/test_post_call_llm_analyzer_regressions.py::test_exactly_filled_head_and_tail_include_their_joining_separator_in_budget`). The regression first failed at 12 001 retained characters, then passed after reserving the joining separator while still keeping whole lines and the correct omitted count.

## Checked and fine

- Spec coverage: R1–R10/R12 otherwise implemented; all 23 TP rows map to observable tests. F1 is the missing R11 distinction; F2 covers a cap boundary missed by TP03/TP19.
- Layers: analysis stays independent of persistence and transport; factory selects shared LLM providers; fact extraction is reused by both analyzers.
- Errors and validation: replies reuse `find_schema_errors`, blank summaries fail validation, known typed provider errors fall back, and external cancellation propagates. Unrelated timeout handling is F1.
- Security and tenancy: masking precedes delimiter neutralisation and shortening; only spoken roles are included; fallback logs omit data and exception text. No new tenant entry point, SQL or shared mutable per-call state. Existing masking limits are explicitly documented.
- Data: no migration, persistence or outbox behavior changed; T11 remains responsible for tenant-scoped reads and short transactions.
- Tests: existing keyword tests retained; new tests use local fakes, no network or new skips; recorded requests are explicitly the observable output of R2. Two missing boundaries identified above.
- Blast radius: `CallAnalyzer` interface and public imports remain compatible; keyword result branches retain their ordering; unknown provider/key failures stay startup errors.
- Repo checks: added-line checks, frozen-test guard, Ruff lint, repository structure and whitespace guard pass.

## Reviewer verification

- `bash .claude/scripts/repo-checks.sh . b94820ea1eb315208994f2dbf3ad2fe150ec3d02` → pass (`OK`).
- Frozen-test guard against main `tests/14-tests.sha` → pass (`OK`).
- `python -m ruff check services shared scripts tests` → pass.
- `python scripts/check_repository_structure.py` → pass.
- `git diff --check` → pass.
- Inline public-interface reproductions for F1/F2 → reproduced both failures; no source modifications.
- `python -m pytest tests/test_post_call_llm_analyzer.py tests/test_post_call_analysis.py -q -p no:cacheprovider` → pass: 41 tests, no skips. These existing tests miss the two reproduced boundaries above.
- Full unit/coverage confirmation → parent running; not signed by this reviewer.
- Docker rebuild/health and demo → not run in the worktree; explicitly main-only after merge. Real Anthropic/model quality → not exercised.

Initial findings: 1 blocker open / 1 major open / 0 minors. Ready pending fixes and parent verification.

## Fixer verification

- Both new regression tests → red before production changes (2 failed for the reported behavior); green afterward.
- `python -m pytest tests/test_post_call_llm_analyzer_regressions.py tests/test_post_call_llm_analyzer.py tests/test_post_call_analysis.py tests/test_llm_client.py tests/test_post_call_processor.py -q -p no:cacheprovider` → pass: 137 tests, no skips.
- Ruff lint → pass; formatting on the two fixer-owned paths → pass.
- Repository structure → pass.
- Added-line repo checks, frozen hashes for the original two test files, and whitespace guard → pass.
- Fixed 2 / not fixed 0. Full confirmation and readiness sign-off remain with the parent; no commits, merges, BASE changes, Docker actions or existing-test edits by the fixer.

## Result

- F1 blocker confirmed and fixed; F2 major confirmed and fixed. Parent re-read both changed hunks and regression tests. Findings open: 0 blockers / 0 majors / 0 minors; 2 fixed.
- Spec rows: 23 green / 23 total; 0 red, disputed or stalled. Two additional review regressions red before fixes and green afterward.
- Development requirements installed via `uv pip install --python .venv/bin/python -r requirements-dev.txt` → pass; shared-worktree smoke → pass (5 tests).
- Owned plus related plus review regression tests → pass (137 tests, no skips).
- Separate execution unit suite → pass (1238 tests, no skips).
- Parent final `scripts/verify_repository.py --coverage` → pass after both fixes (1251 tests, no skips; 81.62% measured coverage, 60% gate). Ruff lint/format (529 files), Mypy (only its 8 configured modules), structure, compileall → pass. Existing Starlette/AnyIO deprecation warning only.
- Added-line repo checks, original frozen test hashes, whitespace guard → pass after fixes. Spec check → pass.
- Docker rebuild/health and `scripts/demo_call.py` → not run in the worktree; required main-only after merge and reported in progress.md.
- Real Anthropic API/model quality → not run; deterministic clients cover the tested behavior. LLM remains opt-in; documented masking limits and the single-worker deadline remain. Passing static/unit/local checks does not establish every production behavior.

Ready: yes

## Merged runtime verification

Merged d6727b0954812fa5d5ebf03d7173c988f2c49ab4 into integrate/001-architecture-revamp under the shared queue lock. No conflicts. Merged quick checks pass: lint/format/structure,137 tests/no skips, repo/frozen/whitespace guards. Main-only Docker rebuild passed; post-call-processor healthy. Simulator demo completed every check with the keyword default; live Anthropic and model quality remain untested. Merge evidence recorded in progress.md; no push.

Ready: yes
