# Review 07 — LLM provider

Base 56d758ce77bea62e790d3e5320c2c8c30b61651e · files 12 · tier deep

## Findings

- **F1 · major · errors and validation** `shared/llm/anthropic_client.py:93` (catch at :96, success validation at :101-105) — intent: every unusable HTTP 200 must become `LlmResponseError` without a retry (R10), and every completed attempt must record its outcome (R16). Failure: an HTTP 200 with `Content-Encoding: gzip` and an async body yielding `b"not gzip"` makes HTTPX decode the body inside `client.post`; it raises `httpx.DecodingError`, which subclasses `RequestError`, not `TransportError`. The exception escapes before `parse_reply` and `_record_attempt`, so the caller's documented fallback exceptions do not catch it and no attempt is counted. This is a malformed successful response, not a network timeout or connection failure. Reproduced read-only with `httpx.MockTransport` and an `AsyncByteStream`: observed `DecodingError`, `isinstance(error, (LlmResponseError, LlmUnavailableError)) == False`, message `Error -3 while decompressing data: incorrect header check`. Fix: retain response status/headers before reading or decoding its body, translate a malformed successful body to a safe `LlmResponseError`, and count exactly one `invalid_reply` outcome. Add a regression asserting the typed error, one server request, metric delta, and no body content in diagnostics. Preserve the existing status-based authentication/retry precedence for malformed non-200 responses.

→ **F1 fixed** in `shared/llm/anthropic_client.py:94`: stream headers/status before reading the body; corrupt successful content becomes a safe `LlmResponseError` and one `invalid_reply` metric. Authentication headers now fail immediately before reading a body, while unreadable non-200 bodies preserve status/header retry policy. HTTP200/no-response transport failures remain retryable. Regression tests: `tests/test_llm_content_decoding.py::test_corrupt_success_is_a_safe_invalid_reply_and_counts_one_attempt`, `test_corrupt_auth_error_still_fails_fast_and_counts_authentication`, `test_corrupt_transient_error_retries_using_status_and_recovers`, `test_authentication_headers_fail_fast_without_reading_timeout_body`, parametrized `test_permanent_error_headers_override_timeout_body`, and `test_success_headers_with_timeout_body_remain_retryable`.

Fixer evidence: initial corrupt-content regressions → 3 failed with raw `httpx.DecodingError`; subsequent auth/permanent-body-timeout regressions → 3 failed due unwanted retries; final owned + regression suite → 89 passed (82 frozen cases + 7 new cases), no skips. Ruff check, repository structure, frozen original-test hash, added-code repo checks and whitespace diff → pass (`OK` where applicable). No existing tests, spec or manifest changed. Full verifier remains the lead's final confirmation; no Docker/real API call was run in this fixer stage.

**Lead disposition F1: confirmed and fixed; final hunks re-read.** Independently reproduced HTTP200 corrupt gzip through MockTransport: raw DecodingError. Existing catch excludes that RequestError subtype.

## Checked and fine

- Spec coverage: all 28 manifest rows map to tests; default settings, factory normalization/fail-fast configuration, abstract package exports, deterministic/schema-valid fake replies, script consumption, and deep copies match R1-R9 and R17. No caller/analyzer integration was added.
- Correctness: supported request schema is recursively checked before I/O; response stop reasons and first-text selection are explicit; retries follow 200 → auth → spend cap → explicit false/true → transient-status precedence; independent completions have separate HTTP clients.
- Layers: interface, vendor adapter, fake, schema functions, metrics, and factory stay within `shared/llm`; shared code imports no service implementation. Settings and environment examples use an additive T07 block.
- Errors and validation: ordinary invalid JSON, wrong top-level shapes, missing/non-string text, enum/type/required/additional-property errors have safe typed paths. F1 records the content-decoding path fixed and regression-tested below.
- Security and tenancy: no database, tenant lookup, route, or authorization behavior is added. Prompt, normal reply values, unknown reply property names and API error messages are excluded from application logs/exceptions; diagnostics use allowed metadata. Per-attempt HTTPX and total asyncio timeouts are present.
- Data: no migrations, SQL, event producers, business state, or idempotency behavior changes.
- Tests: read every line of the 82-case suite; no test deletion, skips, or mock-call assertions. The server records observable HTTP requests. Wrong-tenant/duplicate-event tests are inapplicable to this standalone provider seam.
- Blast radius: package/factory contracts and settings are additive; fake remains the default, and no service runtime is wired here. G8 remains for T14/T17.
- Repo checks: `bash .claude/scripts/repo-checks.sh . 56d758ce77bea62e790d3e5320c2c8c30b61651e` → pass (`OK`); `git diff --check` → pass.

## Verification evidence supplied by execution stage

- Owned tests → 82 passed; standalone unit suite → 778 passed, no skips, one existing deprecation warning.
- Full unchanged `scripts/verify_repository.py --coverage` → pass: lint, format, mypy's configured eight files, structure, compileall; 789 tests passed, no skips, measured coverage 74.09%.
- Cache-write stalls and the temporary-cache/prewarm workaround are recorded in progress.md; these results do not prove live Anthropic behavior or production reliability.
- Docker rebuild, live demo and real Anthropic account call → not run: no service runtime caller is added by spec 07; the spec explicitly scopes them out.

Initial reviewer finding counts: 0 blockers · 1 major · 0 minors; F1 is now fixed.


## Result
- Rows: 28/28 green; 0 red, disputed or stalled. Existing test file hash remains frozen.
- Findings: 0 blockers open; 1 major fixed (F1), 0 majors open; 0 minors open. Lead independently reproduced F1, read the final status/body-handling changes and seven regression cases, and confirmed the fix.
- Owned + review regression tests → pass: 89 passed, no skips.
- `python scripts/verify_repository.py --coverage` → pass on final code: Ruff lint, format (473 files), mypy (configured eight files only), structure, compileall, 796 passed / no skipped tests / one existing Starlette/AnyIO deprecation warning; measured coverage 74.12% (60% gate).
- `bash .claude/scripts/repo-checks.sh <WT07> 56d758ce77bea62e790d3e5320c2c8c30b61651e` → pass (OK); frozen-test guard → pass (OK); `git diff --check` → pass; spec check → pass.
- Cache-I/O workaround: disabled mypy/pytest cache writes; standard timestamp bytecode precompiled from unchanged source into `/tmp/t07-python-cache`; unchanged full verifier then completed. Final coverage data `/tmp/t07-review-final.coverage`. No source/check suppression.
- Docker rebuild, live demo and real Anthropic API → not run: spec 07 adds no runtime caller and scopes these out. HTTP tests use MockTransport; production behavior is not established by these static/unit checks.
Ready: yes
