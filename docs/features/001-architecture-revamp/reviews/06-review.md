# Review 06 — CRM provider

Base 56d758ce77bea62e790d3e5320c2c8c30b61651e · files 8 · tier standard

Read every changed line in the appended contract block, six new `shared/crm` modules, and `tests/test_crm_provider.py`, against the main-checkout spec and 29-row manifest.

## Findings

- **F1 · major · correctness / path safety · confirmed** `shared/crm/mock_http_provider.py:54` and `shared/crm/mock_http_provider.py:120` — intent: E9 and R4/R7 require each store/call id to remain one URL segment without changing the endpoint. Failure: the reused `url_segment` uses `quote(..., safe="")`, which leaves standalone `.` and `..` unchanged; HTTPX removes those segments when building the URL. A no-network reproduction using the public provider methods and `httpx.MockTransport` observed `GET /customers?phone=%2B15550000001` for `store_id=".."` and `PUT /stores/acme-store` for `record.call_id=".."`, instead of the CRM endpoints. TP22 covers `../admin` and `../x`, whose encoded slash prevents normalization, so it misses this case. Fix: ensure dot-only store/call segments are percent-encoded before URL construction within T06-owned CRM code; add a new regression test file for standalone `.` and `..` on read/write paths, keeping the existing frozen tests unchanged.


  → fixed in `shared/crm/mock_http_provider.py:31` (read path:61, write path:127). CRM-local `crm_url_segment` escapes standalone `.`/`..` and delegates all other values to the existing shared encoder. Regression tests: `tests/test_crm_provider_path_safety.py::test_read_dot_store_id_keeps_both_crm_endpoints`, `::test_write_dot_store_id_keeps_crm_outcome_endpoint`, `::test_write_dot_call_id_keeps_crm_outcome_endpoint` (each parametrized for `.` and `..`). Red: 6 assertion failures before the fix. Green: 70 owned cases passed after the fix, no skips. Existing frozen tests/spec/manifest untouched.

Review lead confirmed via independent public-method MockTransport reproduction: GET raw path `/customers?phone=%2B15550000001` and PUT `/stores/acme-store`.

## Checked and fine

- Spec coverage: R1–R15 and TP01–TP29 have implementations and observable assertions, apart from F1's uncovered E9 edge. Provider factory names, exports, frozen records, and signatures match the contract.
- Correctness: two-stage customer/outcomes mapping, latest-first-recorded order, optional fields, memory replacement, blank-input precedence, and outage behavior match the spec apart from F1.
- Layers: shared code imports no service implementation; HTTP mapping stays in the adapter; the factory composes concrete implementations; existing URL encoding and telemetry helpers are reused.
- Errors and validation: reads require 200 and usable object/list shapes; customer-only 404 means absence; writes distinguish permanent 4xx from transient/unexpected statuses. Both request kinds have explicit overridable timeouts. No provider retries were added.
- Security and tenancy: dictionaries and HTTP operations use store scope; wrong-store and same-call-id-across-stores tests cover the boundary. Provider logs contain only allowed stable context and error categories; its spans avoid exception recording that could copy PII. The explicitly accepted automatic HTTPX URL-span limitation remains documented.
- Data: no SQL, migrations, or transaction changes. Outcome PUT and in-memory call-id keys preserve redelivery semantics and first-recorded order.
- Tests: all planned scenarios are represented without skipped/deleted tests. HTTP request assertions inspect the receiving fake server; in-process commerce routes validate mapping and write behavior. Regression coverage is missing only for F1.
- Blast radius: package is additive, existing CRM updater remains untouched, no runtime caller is wired, and the appended contract names the later T11 transition.
- Repo checks: `bash .claude/scripts/repo-checks.sh . 56d758ce77bea62e790d3e5320c2c8c30b61651e` → pass (`OK`).

## Verification evidence

- Reviewer no-network standalone-dot reproduction → confirmed the two endpoint changes described in F1.
- Parent execution evidence: 64 owned tests passed; broader unit suite 760 passed; full unchanged verifier passed with 771 tests, no skips, measured overall coverage 73.99%, all static stages passed.
- Reviewer did not repeat the full suite; the review lead must run its required confirmation after any fix.
- Docker rebuild, compose health, and live-call demo not run: T06 wires no runtime caller, as specified in Verification. Passing static/unit checks does not establish production behavior.

## Fixer verification

- New path-safety regression tests before fix → expected fail: 6 failures, each receiving the wrong HTTP path.
- `pytest tests/test_crm_provider_path_safety.py tests/test_crm_provider.py -q -p no:cacheprovider` → pass: 70 passed, no skips.
- `ruff check services shared scripts tests` → pass.
- `ruff format shared/crm/mock_http_provider.py tests/test_crm_provider_path_safety.py` → pass, both already formatted.
- `scripts/check_repository_structure.py` → pass.
- `git diff --check` and frozen-test guard → pass.
- Full verifier not run by fixer: review lead owns required post-fix confirmation.

## Result

- Requirements/test plan: 29/29 rows green; 70 owned cases passed, no skips.
- Findings: 0 blockers; 1 major confirmed and fixed (F1), 0 major open; 0 minors. Review lead re-read the helper, both URL construction sites and all six new regression cases.
- `ruff check services shared scripts tests` → pass.
- `ruff format --check services shared scripts tests` → pass (472 files).
- `mypy` → pass (configured eight-file scope).
- `scripts/check_repository_structure.py` → pass.
- `compileall -q services shared scripts tests` → pass.
- Post-fix `scripts/verify_repository.py --coverage` → pass: 777 tests passed, no skips; measured total coverage 74.00% against 60% floor; shared/crm modules 100% statement coverage. Existing Starlette/AnyIO deprecation warning remains.
- Added-line repo checks, frozen-test guard and whitespace check → pass.
- Initial cache-writing runs were interrupted after diagnosing slow atomic renames; the unchanged final verifier passed after ignored bytecode prewarming and with Mypy/pytest caches disabled. Coverage data stored in /tmp/spec06-final.coverage.
- Docker build, compose health and live-call demo → not run: T06 adds a provider seam without runtime caller changes; excluded by this spec's Verification section. Static checks and tests do not prove every production behavior. Automatic HTTPX phone-query spans remain the explicitly accepted T17 follow-up.

Ready: yes
