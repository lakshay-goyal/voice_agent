# Review 12 — In-call CRM read tool

Base 94487f1 · files 8 · tier deep

## Findings

None. Blockers: 0 · majors: 0 · minors: 0.

## Checked and fine

- Spec coverage: read every changed file and all 30 TP rows. R1–R14 have behavior assertions; catalog description, schemas, ordering, tool result and fixed error match the contracts. Stored demo config enablement, compose CRM URL and CRM demo remain T17's explicit scope.
- Correctness: trusted customer/store reads precede CRM access; unknown, wrong-tenant and blank caller phones never ask CRM. Absent and disabled providers return fresh not-found dictionaries. Successful snapshots retain name/outcome, mask only full-match trimmed email and convert tags to lists. Adapter caching does not cache results.
- Layers: the tool reuses shared CRM factory/interface and shared tenant-scoped lookup helpers; no new SQL or HTTP implementation in tool logic. Registry/catalog additions remain ordered and match the factory drift check.
- Errors and validation: only documented CRM/timeout/configuration error types are converted; the gateway sees a safe ValueError subclass. The six-second CRM deadline precedes the gateway's eight-second timeout; caller response, failed row and tool.failed payload are verified together. Provider error chains are suppressed before automatic exception recording.
- Security and tenancy: caller arguments cannot select a phone, tenant or store. Missing permissions fail closed before provider execution. Tests exercise identical phones in separate stores and a customer id belonging only to another tenant. Owned warning fields contain tenant/error category only; span attributes, exception events and status omit contact PII. Automatic HTTPX query telemetry remains the preexisting explicitly deferred T06/T17 limitation.
- Data: migration 021 only inserts permissions for existing demo tenant ids, preserves explicit denial with ON CONFLICT DO NOTHING and is idempotent. No applied migration edited, destructive statement, new query loop or new index requirement. Postgres fixtures use outer rollback plus savepoints, so no test outbox row becomes visible to workers.
- Tests: all TP rows map to meaningful return/error/state/event assertions, including gateway retry success/failure/requested states, outage, timeout, JSON serialization and migration replay. Existing tests remain present; fakes do not assert mock invocation counts. Environment-dependent skip paths are documented; this owned run skipped nothing.
- Blast radius: catalog consumers, config defaults, fallback assistant and permission listing pick up the new name through existing shared exports. Existing stored config lists retain their authorization behavior. No unrelated source file changed.
- Repository checks: added-line repo checks, frozen test hashes and whitespace check pass.

## Reviewer validation

- Owned pytest: `tests/test_lookup_crm_contact.py tests/test_crm_tool_permission_migration.py tests/test_voice_tool_catalog.py -q -rs -p no:cacheprovider` → pass, 45 passed / no skips (3.24 s), including real Postgres rollback cases.
- `bash .claude/scripts/repo-checks.sh . 94487f1` → pass, OK.
- Frozen-test guard against main `tests/12-tests.sha` → pass, OK.
- `git diff --check` → pass.
- Inspected completed execution full-verifier log `/tmp/t12-verify-execute.log`: Ruff lint/format, mypy's configured eight modules, structure, compileall and 1086 tests pass; no skips; coverage 79.09%; one existing upstream Starlette/AnyIO warning.
- Docker migration/API rebuild/health → not run by reviewer: worktree contract reserves these for the main checkout after merge. CRM-specific demo → not run, explicitly assigned to T17. Static and unit results do not prove every production behavior.

## Result

- Rows: 30 green / 30 total; 0 red, disputed or stalled.
- Findings: 0 blockers, 0 majors, 0 minors open. Fixer skipped because no findings were confirmed.
- Parent confirmation `python scripts/verify_repository.py --coverage` → pass: Ruff lint/format (510 files), Mypy (configured eight modules only), structure, compileall; 1086 tests passed / no skips (43.15 s), 79.09% measured coverage; one existing Starlette/AnyIO warning.
- Standalone unit suite → pass: 1075 passed / no skips (20.85 s).
- Owned tests → pass: 45 passed / no skips, including real Postgres rollback checks.
- Added-line repository checks / frozen test hashes / whitespace checks → pass.
- Development requirements installed with `uv pip` using the main venv (no pip module).
- Verifier cache workaround: temporary bytecode prefix with direct timestamp-cache writes, Mypy cache disabled, pytest cache disabled. No source or verifier changes for this host-filesystem issue.
- Docker migration, API rebuild and health → not run before merge, required from main checkout after merge. CRM-specific simulator/demo → not run, owned by T17 with demo config enablement and API CRM URL wiring. Real external CRM/Vapi behavior not established by these tests.

- Post-merge validation → pass on BASE: --no-ff merge3727f0bb10262bd87684a160f58d6e6ebc6f236b, additive CONTRACTS conflict resolution, lint/format525/structure/repo/frozen/whitespace,45 owned/no skips. Migration021 applied; rebuilt API/all health-enabled services healthy; readiness200/database+redis true; API logs0 errors/tracebacks; both demo tenants expose persisted allowed CRM permission over HTTP. CRM demo and live configuration wiring remain T17; external providers not run.

Ready: yes
