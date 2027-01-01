# voice_agent — repo contract

Multi-tenant AI customer-support voice agent (Vapi + local simulator). Python microservices; Postgres outbox → Redis Streams → consumers; OTel, Prometheus, Grafana. Every human and agent reads this before changing code.

Rules live once. The service contract — golden rules, events, payloads, ports, interfaces, migrations, scheduler jobs — is `docs/CONTRACTS.md`; read its "Golden rules" before any change and update it first when a contract changes. Code style and naming are defined in `docs/CODEBASE_GUIDE.md` (beginner-readable, SOLID, factories, folders by feature). `AGENTS.md` is the editor-independent entry point. This file adds only what those two guides do not say.

## Map
- `services/<name>/main.py` — one process per service. Event workers start with `run_worker(lambda database, event_bus, settings: XConsumer(...))` (`shared/worker_runner.py`, health on :8080, optional `worker.http_router`). HTTP apps run uvicorn: `api_service` (:8010), `voice_simulator`, `commerce_mock`, `embedding_service`, `sms_gateway_mock`.
- `shared/` — `config.py` (pydantic-settings `Settings`), `database/`, `events/` (envelope, outbox, `BaseEventConsumer`, retry, bus), swappable systems (`commerce/`, `storage/`, `embeddings/`, `task_queue/`), `security/`, `telemetry/`, `tenancy.py`.
- `db/migrations/NNN_name.sql` — applied in name order by `python -m shared.database.migrate`.
- `docs/CONTRACTS.md` (contract) · `docs/ARCHITECTURE_REVIEW.md` (diagram traceability, findings S1-S18, gaps G1-G9) · `docs/REFERENCE.md` §7 (known limitations).
- `services/README.md` and each service's README — ownership, entry points, reference tests. `shared/README.md` — reusable infrastructure. `tests/README.md` — navigation, not coverage claims.

## Layers
Folders by feature. Inside `services/api_service/<feature>/`: `routes.py` (thin: dependencies, call service, map exceptions to `HTTPException`) → `service.py` (logic, guards, feature exception classes at the top, transaction + outbox) → `repository.py` (SQL only; module-level async functions, `tenant_id` first argument and in every WHERE) → `schemas.py` (pydantic request/response models). Workers: `consumer.py` (dispatch table `self.handlers`, never if/elif chains) → small pure-logic modules → `repository.py` → `metrics.py`.

## Reference examples
- HTTP feature: `services/api_service/tool_permissions/`; route that also emits an event: `services/api_service/campaigns/service.py`; register in `services/api_service/main.py` (`include_router`); auth deps `require_tenant` (reads) / `require_writer` (writes) in `dependencies.py`. Skill: `/add-api-feature`.
- Event + consumer: `services/usage_metering/consumer.py`; stateless workflow reaction: `services/workflow_engine/dispatch_table.py`. Skill: `/add-event-consumer`.
- Swappable provider: `shared/commerce/` (`base.py`, `factory.py`, `in_memory_provider.py`, `mock_http_provider.py`), `shared/task_queue/factory.py`. Skill: `/add-provider`.
- Migration: `db/migrations/015_post_call_processing.sql`; queries like `services/api_service/campaigns/repository.py`. Skill: `/add-migration`.
- Scheduled job: `services/scheduler/jobs/sweep_stuck_tools.py`, registered in `services/scheduler/jobs/registry.py`. Skill: `/add-scheduled-job`.

## Shared code to reuse
`Database` / `database.transaction()`, `save_event_to_outbox`, `DomainEvent` + `create_follow_up`, `EventType` constants, `BaseEventConsumer`, `run_worker`, `require_internal_token`, `require_tenant` / `require_writer`, `get_logger`, telemetry `metrics.py`/`tracing.py`, `shared/security/redaction.py`, `shared/security/signatures.py`, every `create_<thing>(settings)` factory, `get_settings()`.

## Deliberate repetition and known debt
- Small feature exceptions live at the top of `service.py` and routes translate them. If that list grows enough to obscure the service, move it into the feature's own `errors.py`; never create a repository-wide catalog of unrelated errors. The codebase guide is the source for this convention.
- Another tenant's id answers 404, the same as a missing id.
- `services/call_dispatcher/repository.py` keeps the established `DispatchRepository` facade; SQL lives in named `*_repository.py` modules. New queries are module functions in the owning repository.
- `shared/events/event_bus.py` keeps legacy imports compatible; contracts, Redis transport, and selection now live in `base.py`, `redis_stream_event_bus.py`, and `factory.py`.
- Read the current status of gaps and findings in `docs/ARCHITECTURE_REVIEW.md`; do not treat a structure refactor as proof of production reliability.

## Generated files (never hand-edit)
None in source. `infra/grafana/dashboards/*.json` are exported from Grafana; edit them through Grafana and re-export.

## Tests
- pytest; flat `tests/test_<module>.py`, each with a module docstring saying what it proves and whether Docker is needed. Async code runs through `asyncio.run(...)` inside the test (the repo does not use `pytest.mark.asyncio`). Fakes are small `class Fake...` in the test file or the repo's in-memory implementations. HTTP apps are tested in-process with `httpx.ASGITransport` / `TestClient`.
- Set `os.environ.setdefault("TELEMETRY_ENABLED", "false")` at the top like the siblings.
- Tests needing Postgres/Redis skip when unreachable (`pytest.skip` in the fixture); container tests live in `tests/integration/` with a module-level `pytestmark = pytest.mark.skipif(...)`.
- Owned tests: `.venv/bin/python -m pytest tests/test_<x>.py -q`. All unit tests: `.venv/bin/python -m pytest tests -q --ignore=tests/integration`.

## Verify
- Install development tools: `.venv/bin/python -m pip install -r requirements-dev.txt`.
- **Quick**: `.venv/bin/python -m ruff check services shared scripts tests`, `.venv/bin/python scripts/check_repository_structure.py`, and the owned tests.
- **Full**: `.venv/bin/python scripts/verify_repository.py --coverage`; when the change touches a service's runtime, also `docker compose up -d --build <service>` and `docker compose ps` shows it healthy, plus `.venv/bin/python scripts/demo_call.py` for live-path changes.
- Ruff checks all Python source and tests. Mypy checks only the explicit eight-module list in `pyproject.toml`; never present that as application-wide type safety. CI runs the same verifier with `--unit-only --coverage`; container and emulator checks remain separate.
- Report each command as pass / fail (first error) / not run (why).

## Repo checks
`bash .claude/scripts/repo-checks.sh <worktree> <base-sha>` greps added lines only and must print `OK` for new code.

## Worktree setup
Commit or stash work in the files a spec touches first: a worktree starts from the committed base. Inside `.claude/worktrees/<slug>-NN`: symlink the main checkout's `.env` and use the main checkout's venv (`<main>/.venv/bin/python`), running commands from the worktree root so `shared` and `services` import from it. Smoke: `<main>/.venv/bin/python -m pytest tests/test_shared.py -q`. Containers belong to the main checkout's compose project; a worktree never runs `docker compose`.

## Definition of done
`docs/REVIEW_HANDOFF.md` §6 plus:
- Every added or changed behaviour has a test that fails without the change, error paths and the wrong-tenant case included.
- `docs/CONTRACTS.md` updated first when an event, route, table, interface or job changes; `ARCHITECTURE_REVIEW.md` when a gap or finding moves.
- `/feature-review` reports zero blockers and zero majors, or the PR body lists what remains; every check not run is named.
- Only this compose project is touched; other containers on this machine are left alone.

## Skills
Feature lifecycle: `/feature-build` (orchestrator) → `/feature-init` → `/feature-explore` → `/feature-workflow` → `/feature-spec` → `/feature-worktree` → `/feature-tdd` → `/feature-execute` → `/feature-review`. Feature state lives in `docs/features/<slug>/`; read `progress.md` and `decisions.md` first.
Scaffolding: `/add-api-feature`, `/add-event-consumer`, `/add-provider`, `/add-migration`, `/add-scheduled-job`. Meta: `/skill-generator`.
Agents: `code-reviewer`, `review-fixer`, `spec-reviewer`, `edge-case-finder`.
