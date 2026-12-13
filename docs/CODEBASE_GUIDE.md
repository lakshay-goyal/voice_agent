# Finding and changing code

Start with the [root README](../README.md) to run the application, then the
[service map](../services/README.md) and the README in your service. Read the
[contracts](CONTRACTS.md) before changing an event, database table, route, or
provider interface. The [guide assessment](REPOSITORY_GUIDE_REVIEW.md) explains
how the supplied production repository guide applies to this Python project.

## Where each responsibility lives

Features stay together. For example, everything needed to change customer
management is in `services/api_service/customers/`:

| File | Question it answers | What belongs here |
| --- | --- | --- |
| `routes.py` | How does an HTTP caller use this feature? | FastAPI parameters, authorization dependencies, service call, domain error to HTTP response |
| `schemas.py` | What input and output are valid? | Pydantic request and response models; format, length, required fields |
| `service.py` | What does the feature do? | Business guards, sequencing, transactions, response assembly, typed feature errors |
| `repository.py` | How do we store and find its data? | Parameterized SQL and row conversion; tenant filters |
| `metrics.py`, when needed | What do we measure? | Prometheus metric definitions |

The normal path is `routes → service → repository → database`. A pure
calculation needs no repository. A static HTML route needs no service. Keep
those cases small rather than introducing empty layers.

Worker entry points follow `main → consumer/worker → focused business modules →
repository`. A consumer receives a transaction connection from
`BaseEventConsumer`; pass that same connection to every write and outbox save.
`main.py` and named `create_*` functions compose dependencies at process startup.

Repositories can accept a database for a single independent query or a
connection for operations in a caller-owned transaction. They must not open
an extra transaction when a caller already owns one. A repository may convert
a row to a plain dict or a small data object; it must not decide eligibility,
send HTTP requests, translate HTTP errors, or publish an event.

Shared infrastructure owns its own persistence primitives: outbox writes,
consumer deduplication, migrations, and the common call scheduling operation.
These are deliberate exceptions to the service repository rule. `shared/`
never imports `services/`.

## Names that explain intent

Use Python's `snake_case` for files, functions, and variables, `PascalCase` for
classes, and `UPPER_SNAKE_CASE` for constants. Name the business action and its
object. Longer names are welcome when they remove a guess.

| Avoid | Prefer | Why |
| --- | --- | --- |
| `utils.py`, `helpers.py`, `manager.py` | `invoice_totals.py`, `recording_downloader.py` | The file reveals the work it owns |
| `process(data)` | `schedule_campaign_customer(...)` | The caller can understand the action |
| `cfg`, `res`, `fn`, `conn` in new feature code | `agent_config`, `response`, `handler`, `connection` | Readers do not need to expand abbreviations |
| `valid` | `customer_has_consent`, `is_default` | A boolean reads as a statement |
| `Error`, `NotFound` | `CustomerNotFoundError` | Failure names identify their feature |

`customers/service.py` is already a descriptive path; renaming it to
`customer_management_feature_service.py` adds repetition. When a feature needs
several files of the same kind, include the concern: the dispatcher has
`call_job_repository.py`, `dial_attempt_repository.py`, `call_repository.py`,
and `eligibility_repository.py`. Its old `repository.py` is a compatibility
facade with explicit forwarding methods, so existing callers keep working.

Use small functions with direct control flow. Prefer an early return to deep
nesting. Extract a named step when it makes a workflow easier to follow; do not
split every line into another function. Module and class docstrings explain
their purpose. Comments explain a reason, such as why a row lock or an
idempotency key is necessary. Keep public imports compatible when moving code.

## SOLID with examples from this project

| Principle | Practical rule | Example |
| --- | --- | --- |
| Single responsibility | Separate transport, decisions, storage, and provider calls | Customer API layers; billing `InvoiceCloser` and `PaymentCharger` |
| Open/closed | Add an implementation behind an existing interface | Storage providers; scheduled jobs registered in `jobs/registry.py` |
| Substitution | A fake and a real provider must honor the same contract | `CommerceProvider`, `PaymentProvider`, `EmbeddingProvider` |
| Interface segregation | A contract describes a focused capability | `CallAnalyzer`, `CrmProvider`, `SmsSender` |
| Dependency inversion | Pass dependencies explicitly; choose vendors at composition | `create_billing_worker`, `create_event_bus`, provider factories |

A stateless operation can be a function. Use a class when it owns state or
several related operations sharing dependencies, and an interface when there
are interchangeable implementations. A constructor for a trivial calculation
does not improve its structure. Prefer composition to inheritance; consumers
inherit only the common event-processing lifecycle.

Existing classes with injected dependencies can be constructed in a small
FastAPI dependency function. New vendor clients belong behind a provider
factory. Avoid service locators, automatic dependency discovery, generic base
repositories, and abstract interfaces with only one useful implementation.

## Patterns and their actual homes

| Pattern | Where | Reason |
| --- | --- | --- |
| Repository | Each feature's `repository.py` or named `*_repository.py` | Keep SQL discoverable and tenant-scoped |
| Strategy + adapter | `shared/storage/`, `shared/commerce/`, `shared/embeddings/`, provider folders | Replace a vendor with a local implementation |
| Factory | Provider `factory.py`; process `create_*_worker` functions | Explicit dependency wiring |
| Template method | `shared/events/base_consumer.py` | One deduplication, transaction, retry, and acknowledgment lifecycle |
| Command | `services/task_queue/commands.py`, scheduler job classes | Name an action that can be delayed or retried |
| Publish/subscribe + transactional outbox | `shared/events/`, `services/outbox_relay/` | Commit a business change and its event together |
| Dispatch table | Consumer `self.handlers`, workflow `dispatch_table.py` | Make each reaction easy to find and add |
| Facade | Dispatcher `repository.py`, legacy `events/event_bus.py` exports | Move code without breaking existing imports/callers |

The shared [tool catalog](../shared/voice/tool_catalog.py) owns advertised tool
descriptions and argument schemas. The API registry owns implementation
construction and checks its names against that catalog. Shared contracts do
not import API implementation classes.

## Validation and errors

Pydantic models validate external data at the boundary. A business rule, such
as whether a customer belongs to the calling tenant, belongs in the feature
service. Put a repeated or substantial guard in a named function or method.
Use a domain-specific exception class for an expected failure. Keep a small
feature's exceptions at the top of its `service.py`; extract `errors.py` if
that list becomes difficult to scan. Do not add a repository-wide catalog of
unrelated errors or make a business service import FastAPI.

Routes map those exceptions to existing HTTP status codes and messages. An
unknown resource and another tenant's resource both return 404. Repository
errors should propagate unless the service can translate a known constraint
failure into a meaningful feature error. A broad catch is appropriate at a
worker/job boundary that records failure and supports retry; feature logic
should catch specific failures.

Money stays `Decimal` through calculations and SQL. New events and money API
fields use decimal strings. The existing `/api/usage/summary` numeric response
is retained for compatibility; its conversion belongs to the presentation
mapper `admin/usage_summary.py`, not a pricing calculation.

## Following one feature end to end

Start with `api_service/customers/routes.py`, then its schemas, service, and
repository. Follow its in-process HTTP tests in
`tests/test_customer_call_artifact_api.py`. For an event-emitting feature, read
`api_service/campaigns/service.py` → `workflow_engine/dispatch_table.py` →
`campaign_workflows.py` → `shared/scheduling/call_scheduler.py`.

The outbound path continues through `task_queue/consumer.py` → delayed command
delivery → `call_dispatcher/routes.py` → `dispatcher.py`. Eligibility refusal
recording and provider request construction have their own named modules.
After the call, `call_lifecycle` finalizes once, `post_call_processor` performs
follow-up work, `usage_metering` rates usage, and `billing` invoices rated usage.

## Before considering a feature finished

1. Search for an existing operation and use the reference shape above.
2. Identify the service, input/output contract, tenant owner, and transaction.
3. Keep required input validation in schemas and business rules in services.
4. Save state and its event together. Define idempotency before adding a retry.
5. Test the happy path, meaningful failures, wrong tenant, and duplicate delivery
   when relevant. Assert returned data, state, events, or errors. Use local
   providers and small fakes. For a provider adapter, inspect serialized data
   and observable delivery behavior rather than only mock call counts.
6. Update contracts and the owning README when behavior or ownership changes.
7. Run `python scripts/verify_repository.py`; review the diff and skipped tests.
   For runtime changes, rebuild the affected Compose services and run the demo.

## Checks that keep this consistent

Install with `python -m pip install -r requirements-dev.txt` inside your virtual
environment. `python scripts/verify_repository.py` runs Ruff lint and format
checks, selected Mypy checks, architecture checks, compilation, and pytest.
Add `--coverage` for a measured coverage report. `--unit-only` excludes the
optional integration directory; some root tests still need Postgres and skip
when it is unavailable. Always read pytest's skip summary.

The [architecture checker](../scripts/check_repository_structure.py) checks
every runtime module: shared code cannot import services, route files cannot
import repositories or start transactions, business modules cannot run raw
database queries, and services/repositories cannot import HTTP frameworks.
It checks import and call syntax, not tenant security, query correctness,
concurrency, or dynamic imports. Behavior tests and review remain necessary.

Mypy currently covers the eight modules listed in `pyproject.toml`, including
core billing/call rules and repository tooling. It does not type-check the
whole application. Coverage reports enforce the guide's 60% overall floor;
the measured baseline is recorded in the guide assessment. An 80% changed-line
gate still needs a defined comparison branch and is not enforced yet.
CI runs the same command with `--unit-only --coverage`; it does not run Docker
or prove a successful live call. The default full pytest run includes available
integration tests. Cloud emulator tests require `requirements-gcp.txt` and
`docker compose --profile emulators up -d`.

## Domain vocabulary

| Term | Meaning |
| --- | --- |
| Tenant | A customer company; its data and credentials are isolated |
| Call job | An intention to place an outbound call at a chosen time |
| Dial attempt | One provider request for that job, tracked by an idempotency key |
| Call | Our record of a conversation; provider call IDs are separate |
| Finalized call | A call whose terminal outcome has been saved and emitted once |
| Post-processing | Artifacts, analysis, CRM, notifications, and callbacks after finalization |
| Rated usage | A billable quantity with its price already calculated |
| Accrued charges | Usage already added to open invoices |
| Inbox | Deduplicated provider webhooks accepted by the API |
| Outbox | Events committed with business state, awaiting publication |
| Dead letter | A persistently failed event retained for investigation and replay |

Use these same terms in names, contracts, and tests. Record an architecture
decision when a real trade-off will otherwise be hard to understand later;
ordinary file extraction does not require a ceremonial RFC.
