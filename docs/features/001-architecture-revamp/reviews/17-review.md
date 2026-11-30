# Review 17 — Live-path proof and docs

Base `6f2bf4b2a2f98e910fcacb3bb19cb28daa038658` · files 31 (21 tracked changes + 10 new files) · tier standard

Read every changed line, including new tests, and checked the main feature spec/manifest. The worktree is rebased after T14–T16. No production, spec, existing test or runtime changes made by the reviewer.

## Findings

- **F1 · major · spec coverage / documentation** `docs/ARCHITECTURE_REVIEW.md:54` — intent: update the numbered call-workflow rows in section 8 while retaining historical build evidence. Failure: the numeric-row replacement also changed section 1's Customer row 5 and Cloud Storage row 20 (`:69`), plus section 3's Commerce row 5 (`:422`), into config-first/CRM workflow text. The section-1 rows now have the wrong number of table cells and no longer describe their named diagram boxes. Section 3 assigns config/call code to the Commerce build step. This contradicts the new historical-evidence statement at `:194`; existing tests only inspect section 8 and miss the damage. Fix: restore those three historical rows verbatim from BASE, keep the intended section-8 edits, and add a regression proving repeated numeric IDs outside section 8 retain their original topics/columns.

  Lead verification: **confirmed** — compared sections 1/3 against BASE originals; the three rows lost original topics/columns.
  → fixed in docs/ARCHITECTURE_REVIEW.md:54, :69, :422; restored all three original historical rows byte-for-byte (tests: tests/test_architecture_docs_review_regressions.py::test_review_f1_historical_box_ids_keep_topics_and_table_columns and ::test_review_f1_historical_build_step_keeps_commerce_scope).

- **F2 · major · correctness / R14** `scripts/demo_call.py:235` — intent: return `messages_count` first, otherwise the length of a messages list, otherwise zero. Failure: Python eagerly evaluates `len(search_body.get("messages", []))` before calling `dict.get`. Thus `{"messages_count": 1, "messages": null}` raises `TypeError` instead of returning 1; `{"messages": null}` also raises instead of returning 0; `{"messages": "oops"}` incorrectly returns 4 although it is not a list. The Mailpit check catches HTTP errors and ValueError, so this escapes the boolean failure flow. All three were reproduced without network. Fix: check the primary field before evaluating fallback, and use a list type check for the fallback; add red→green cases for primary-count precedence and non-list messages.

  Lead verification: **confirmed** — direct parent probes reproduced TypeError with a primary count plus null messages and with null fallback.
  → fixed in scripts/demo_call.py:234; primary count checked first, fallback counts lists only (test: tests/test_demo_call_review_regressions.py::test_review_f2_mailpit_primary_count_precedes_list_only_fallback).

- **F3 · major · errors / R24** `scripts/demo_call.py:345` — intent: accept only a 2xx scheduler response whose body has `status == "succeeded"`; otherwise fail the driven proof cleanly. Failure: a 200 JSON array (for example `[]`) reaches `.get` and raises uncaught `AttributeError`, aborting the demo instead of returning False. Reproduced with `httpx.MockTransport`; a JSON string/null has the same problem. Fix: decode the body, verify it is a dict before inspecting status, and add red→green non-object 2xx response cases. Preserve the existing HTTP/timeout/409 behavior.

  Lead verification: **confirmed** — parent MockTransport probe reproduced AttributeError for a 200 JSON array.
  → fixed in scripts/demo_call.py:331; successful JSON must be an object before status is inspected (test: tests/test_demo_call_review_regressions.py::test_review_f3_scheduler_non_object_json_fails_cleanly).

- **F4 · minor · documentation** `docs/architecture_insights.html:275` — intent: the workflow map identifies the merged implementation. Failure: A13 still cites `NotificationConsumer._record_success` and `_record_failure`, both removed by T09; the corresponding Markdown A13 row was updated to `_record_result`. These two HTML references have no matching symbols in the merged consumer. Fix: update the A13 data row to cite `_record_result` and include it in a reference regression, leaving renderer code unchanged.

  Lead verification: **confirmed** — HTML A13 still lists the removed symbols; merged consumer only has _record_result.
  → fixed in docs/architecture_insights.html:275; A13 cites _record_result (test: tests/test_architecture_docs_review_regressions.py::test_review_f4_notification_result_map_cites_live_symbol).

- **F5 · minor · review evidence** `docs/features/001-architecture-revamp/tests/17-manifest.md:7` — intent: map each spec-17 TP row to its behavior test. Failure: the manifest generator collected every same-numbered TP across earlier specs: TP01 lists 14 unrelated tests (provider timestamps, secret guard, retention, etc.) along with the correct CRM scenario test. This repeats through TP42 and makes the evidence mapping misleading and difficult to audit. Fix: restrict manifest references to spec-17's owned test files (plus the deliberate TP02 baseline guards), retaining every TP01–TP57 row and its status.

  Lead verification: **confirmed** — manifest references were collected across every test module; corrected by lead to the eleven owned test files, preserving all57 rows/statuses.
  → fixed by lead: owned-file filter applied to manifest; all57 mappings remain nonempty and green. No existing tests changed.

## Checked and fine

- Spec coverage: R1–R13/R15–R28/R39 live flows, seeded config updates, Compose wiring and main exit propagation are present; the owned tests map to the intended behavior despite manifest reference noise. Findings above cover the discovered gaps.
- Correctness: deterministic 42-second provider timestamps; bounded scheduler retries/status waits; missing-report finalization, late enrichment and forwarding proof use tenant APIs. The duplicate late report body is deterministically rebuilt from stable call data.
- Layers: runtime additions stay in the simulator scenario/factory; the script uses its explicitly specified one-off parameterized SQL helper. No service layer or shared provider seam is bypassed.
- Security/tenancy: the ageing UPDATE filters tenant, call and expected status; webhooks carry the provider secret; scheduler uses settings token and explicit timeout; integration reads another tenant's CRM/driven calls and expects 404. No new production credentials or raw PII logging added.
- Data/idempotency: no migration edits; existing configs update through versioned tenant API, with rejected PUT stopping before activation. Duplicate late-report proof checks one enrichment/finalization/voice row and stable notification IDs.
- Tests: new behavior/failure tests use small transport fakes, preserve previous assertions, and use the required module-level live-stack skip probe. No tests deleted or disabled. Found errors were not covered by existing parameter cases.
- Blast radius: no remaining importers of removed ALL_NINE_TOOLS; shared catalog supplies the complete seed list. Stale text changes in other files are covered by the lead's Q1 ownership decision. All appended task-contract blocks from the T03 heading onward are byte-identical to BASE.
- Docs/map: authorized arrays and KPI text changed while renderer/style/static historical list remain intact. The measured 1365-unit milestone is backed by the supplied log. L1–L22 and retained operational limits are present; no real-provider/production reliability claim inferred from local tests.

## Reviewer verification

- `bash .claude/scripts/repo-checks.sh . 6f2bf4b` → pass (`OK`).
- `git diff --check` → pass.
- Focused scenario/seed/demo/doc tests → pass: 75 tests, no skips (3.08 seconds).
- Direct R14 probes → reproduced the two TypeErrors and incorrect non-list length above.
- Direct R24 MockTransport probe → reproduced `AttributeError: 'list' object has no attribute 'get'`.
- Direct A13 symbol checks → both old symbols absent; `_record_result` exists.
- Independent full verifier / Docker / live mutations → not run, avoiding interference with the lead's exclusive runtime slot; lead log records 1386 passed/no skips,82.30% coverage and the expanded demo passed. This evidence does not override the confirmed local failures above.

Review findings: 0 blockers, 3 majors, 2 minors. Lead confirmation and fixes required before sign-off.
## Fixer verification

F1–F4 fixed; F5 was already corrected by the lead. No findings left unaddressed by the fixer; lead confirmation/sign-off remains required.

- New review regressions before fixes → 10 failed for the confirmed bugs, 1 intentional existing compatibility case passed; log `/tmp/spec17-review-regressions-red.log`.
- New review regressions after fixes → pass: 11 tests, no skips (0.98 s).
- Owned suite plus new regressions → pass: 102 tests, no skips (3.75 s).
- Ruff lint → pass; format check → pass (544 files).
- Repository structure → pass; added-line repo checks → pass (`OK`); frozen original eleven test files → pass (`OK`); whitespace → pass.
- All appended T01–T16 contract text → unchanged; the three historical rows → exactly equal to BASE.
- Full verifier / broad unit remeasurement / Docker / live mutation → not run by fixer, as assigned to the lead. Unit milestone/KPI unchanged by fixer.

## Result

- Findings: 0 blockers; 3 majors fixed, 0 open; 2 minors fixed, 0 open. Lead confirmed all fixes and re-read only the changed helper/doc/HTML hunks and new regressions.
- Spec rows: 57/57 green; 0 red, disputed or stalled. Manifest now maps only owned tests; all seven original scenario regressions explicitly preserved.
- Development requirements install (`uv pip install --python .venv/bin/python -r requirements-dev.txt`) → pass; worktree smoke → pass (5 tests).
- Spec check → pass (`OK`); TDD tests-only guard/snapshot → pass (76 expected red cases, 15 existing compatibility cases; 11 files frozen).
- Owned plus review regressions → pass (102 tests, no skips); new regression red proof → 10 failed / 1 compatibility pass, then 11 passed after fixes.
- Final `pytest tests -q --ignore=tests/integration -rs` → pass (1376 tests, no skips; HTML milestone measured from this run).
- Final unchanged `scripts/verify_repository.py --coverage` → pass (1397 tests, no skips; 82.30% coverage, 60% gate). Includes all 10 new live integration cases and 11 existing integration cases. Log: `/tmp/spec17-review-confirm.log`.
- Ruff lint/format (544 files), Mypy (8 configured modules only), repository structure and compileall → pass through the full verifier.
- Added-line repo checks, frozen original tests, whitespace, preserved appended contracts, historical sections 1/3 and HTML data-only guards → pass.
- R38 → pass: rebase onto BASE6f2bf4b after T14–T16; doc/HTML file-and-symbol checks passed against merged implementations.
- MAIN-project preview Compose build/start/health → pass; expanded demo → pass (all existing/new checks). Compose ran from MAIN with the worktree build context; no BASE source mutation. Parent holds the exclusive shared merge/runtime lock after explicit16→17 handoff.
- Verification redirects bytecode/coverage to `/tmp` and disables Mypy/pytest caches; source/verifier unchanged. One existing Starlette/AnyIO deprecation warning.
- Required merged-branch quick checks and MAIN-source rebuild/demo/live rerun follow the merge. No real Vapi, Anthropic API or production cloud/provider account tests run (outside this local proof); passing static/unit/local checks does not establish every production behavior. No tests skipped; no pushes.

Ready: yes
