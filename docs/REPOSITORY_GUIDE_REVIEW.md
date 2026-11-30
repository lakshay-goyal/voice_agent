# Applying the production repository guide

Reference: the supplied `../production-ready-repository-guide.html`, read on
2026-11-30. This assessment maps its practices to the actual Python/FastAPI
project. It applies the architectural principles while retaining straightforward
Python functions and the existing public contracts.

## What changed

The initial structure already grouped API features and worker services well.
The main gaps were business work inside routes, mixed persistence concerns in
the dispatcher, mixed event-bus responsibilities, billing startup wiring inside
the consumer, duplicated tool contracts, and checks that were not configured
for all contributors.

- API feature routes now delegate business and read orchestration to services.
  Pydantic schemas validate input, typed feature errors describe expected
  failures, and routes translate those failures to the existing HTTP responses.
- Dispatcher SQL is separated into call jobs, calls, dial attempts, and
  eligibility repositories. Its explicit facade preserves the existing API.
  Refusal recording and outbound request construction have named modules.
- Billing's composition root wires HTTP jobs and provider dependencies.
  `InvoiceCloser` owns invoice finalization; `PaymentCharger` owns provider
  charging and reconciliation. Compatibility delegates preserve old callers.
- Event-bus contracts, Redis transport, and factory selection are separate.
  Legacy imports remain available, and optional Google dependencies stay lazy.
- A shared tool catalog owns advertised JSON schemas; API registry validation
  catches missing, extra, or duplicate implementations.
- Auth lookups, webhook inbox writes, and scheduler lock queries live in
  repositories. API key hashing no longer makes tenant business code import
  HTTP dependencies. Agent configuration edits have named content/default
  steps inside the same transaction.
- All runtime classes and public modules/packages have purpose docstrings.
  Python files use one formatter. Every service has a reading guide, supported
  by a service map, shared-code guide, test index, and domain glossary.
- Pinned development tools, repository boundary checks, an overall coverage
  floor, and CI provide a repeatable quality gate.

No schema migration, event schema, route path, or deliberate public money
representation was changed. Existing error statuses and transaction ownership
were preserved. The old numeric usage-summary response is isolated in its
presentation mapper; new money contracts continue to use decimal strings.

## Assessment by guide section

| Section | Application here | Evidence or remaining scope |
| --- | --- | --- |
| 1. Repository anatomy | Applied | `services/`, `shared/`, `db/`, `infra/`, `tests/`, and guides have distinct ownership; no folder rename was needed |
| 2. Per-app deploy ownership | Partial | Services have independent Compose commands; this pass adds check CI, not a production release pipeline or app-specific image tagging |
| 3. Layered stack | Applied to runtime structure | Routes delegate to services; SQL lives in repositories or documented shared infrastructure primitives; architecture scanner enforces boundaries |
| 4. Request flow and injection | Applied | Explicit service/provider dependencies; caller-owned transactions and shared scheduling are preserved |
| 5. Naming | Applied | Python naming conventions plus descriptive concern modules; domain folders provide context for `service.py` and `repository.py` |
| 6. SOLID | Applied | Responsibility splits, provider interfaces, explicit factories, small focused classes/functions; examples in the codebase guide |
| 7. Object-oriented design | Adapted | State and replaceable providers use classes/interfaces; pure operations remain readable functions, rather than requiring a class for each guard |
| 8. Design patterns | Applied where useful | Repository, adapter, strategy, factory, command, template method, outbox/pub-sub, dispatch table, and compatibility facade have named examples |
| 9. Validation | Applied | Structural input rules in Pydantic schemas; tenant ownership and business guards in services |
| 10. Errors | Adapted | Typed feature errors with local HTTP mapping; services stay independent of FastAPI. A single global HTTP-aware error hierarchy was not introduced |
| 11. Frontend architecture | Limited applicability | Dashboard is a static HTML app served by a thin route; React/GraphQL/store conventions do not apply |
| 12. Testing | Applied with limits | Existing and added behavior tests, infrastructure tests, measured coverage, 60% overall floor. 80% changed-line coverage is not yet automated |
| 13. Definition of done | Applied | One verifier, explicit skips, diff review, and separate runtime/demo checks |
| 14. Governance | Applied | Editor-independent `AGENTS.md`, existing `.claude/` rules, canonical codebase guide, Ruff, selected Mypy, and GitHub check workflow |
| 15. Skill system | Already present | Existing `.claude/skills/` and hooks remain; no unrelated skill system added |
| 16. Scaffolding recipes | Already present | Existing API/provider/consumer/migration/job skills point to repository examples |
| 17. Feature lifecycle | Available for larger features | Existing feature workflow is retained; ordinary refactors do not require placeholder PRDs or speculative product specifications |
| 18. Spec pipeline | Available | Existing spec template/check script remain; no new product spec or contract was required for the preserved behavior |
| 19. Worktree/TDD flow | Adapted to this task | Work was applied to the requested checkout with scoped parallel ownership; regression tests and review validate moves. No claim of a red-first run for every moved line |
| 20. Review and insight | Applied | Independent review of API/dispatcher/event-bus behavior; nested-JSON poison handling finding fixed and covered; this assessment records evidence |
| 21. RFC | Not required for these moves | Existing interfaces are retained; no new irreversible architecture choice was introduced |
| 22. Domain vocabulary | Applied | Tenant, call job, dial attempt, finalization, rated usage, inbox/outbox, and dead letter defined in the codebase guide |
| 23. Orchestration | Applied | Fresh, bounded agent tasks and separate review; tooling does not expose a hard 30% context limit, so no hard cap is claimed |
| 24. Onboarding | Applied | Root entry point → service README → reference flow → relevant tests → common verification command |
| 25. Quick reference | Applied with Python adaptations | Explicit boundaries, names, provider factories, typed errors, behavior tests, and honest verification are documented and checked |

## Verification and limits

Before changes, pytest reported **579 passed, 24 skipped** while local
infrastructure was stopped. After restarting the project's infrastructure, the
first complete verification reported **700 passed, 7 skipped**, with **72%**
overall statement coverage. The seven skips were optional GCS/Pub/Sub emulator
tests. A separate CI-style run with Postgres intentionally unreachable reported
**684 passed, 12 skipped**, with **66%** coverage; those skips were the root
database-backed tenant/login tests. These are observations, not a claim that
every failure mode is covered.

Final verification with local infrastructure and optional emulators running:

| Check | Result |
| --- | --- |
| `python scripts/verify_repository.py --coverage` | **707 passed, zero skipped**, one existing Starlette/AnyIO deprecation warning; **73.50%** statement coverage |
| Ruff lint and format | Passed across all 464 Python files |
| Mypy | Passed for the eight explicitly configured modules |
| Architecture scanner | Passed across every runtime module |
| Compilation | Passed for services, shared code, scripts, and tests |
| Added-line repository checks and diff whitespace | Passed |
| `docker compose up -d --build` | Passed; migration process exited successfully |
| Compose state | 28 running services including the optional emulators; all 21 configured health checks healthy; no unexpected stopped/restarting services |
| `python scripts/demo_call.py` | Passed: two tenants, 10 initial calls, transfer, campaign, commerce-triggered job, recording download, two no-answer redials, invoice/payment |
| Recent runtime logs for API/dispatcher/billing/scheduler/post-call/outbox | Zero error/traceback lines in the checked post-build window |
| Operational telemetry | All 17 Prometheus targets up; latest commerce trace spans 13 services in Jaeger |
| Documentation links | New contributor/service/shared/test guides resolve locally |

The full suite includes all 11 integration tests. Offline and full-runtime
results have different coverage because database and emulator paths differ;
neither is presented as a guarantee of untested provider/concurrency behavior.

The verifier checks Ruff lint/format across all Python source and tests,
architecture across every runtime module, Mypy on the eight named modules,
compilation, and pytest. Mypy is intentionally incremental, not application-wide.
CI uses `--unit-only --coverage` and does not start containers. The 60% overall
coverage floor is enforced when coverage is requested; CI always requests it.
Changed-line coverage needs a configured comparison branch before its 80% gate
can be implemented reliably.

## Remaining work requiring separate design or evidence

This refactor improves consistency and navigation; it does not certify the
application as production-ready. Known architecture/runtime limitations in
`ARCHITECTURE_REVIEW.md` remain unless explicitly updated there. In particular:

- External storage/CRM/notification work inside some consumer transactions
  still needs a separate follow-up-event design to shorten lock duration.
- Provider model/voice names remain part of the current Vapi assistant builder;
  the tool contract drift is fixed, while broader provider configurability is open.
- Some historical modules still contain broad worker/job error boundaries and
  permissive simulator response parsing; these need behavioral changes and
  targeted tests before tightening their contracts.
- Type coverage is partial, concurrency testing is bounded, and local mocks or
  emulators do not prove behavior against paid production provider accounts.
- Production deploy isolation, full transitive dependency locking, and an
  80% changed-line coverage gate remain outside this structure change.

Use the [feature completion checklist](CODEBASE_GUIDE.md#before-considering-a-feature-finished)
for each future feature; good structure makes review easier, while tests and
runtime evidence establish what actually works.
