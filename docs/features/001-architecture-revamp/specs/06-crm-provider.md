# Spec 06 — CRM provider

Feature: 001-architecture-revamp · Task: T06 · Tier: standard · P: P7 · Depends: —

## Problem
Only the post-call processor can talk to a CRM, and only to write: `services/post_call_processor/crm/base.py:29-38`
`CrmUpdater.record_call_outcome` has no read method, so nothing can look a contact up during a live call (gap G7).
When this task is done, `shared/crm/` holds one `CrmProvider` with `find_contact` (read) and `record_call_outcome`
(write), three implementations (`memory`, `disabled`, `mock_http` against the commerce-mock) and
`create_crm_provider(settings)`. No caller changes here: T11 moves the post-call write onto it, T12 adds the in-call read tool.

## Requirements
- **R1** (P7) The `shared.crm` package shall export `CrmProvider`, `CrmContact`, `CallOutcomeRecord`, `CrmUnavailableError` and `create_crm_provider` with exactly the shapes in Contracts; `CrmProvider` shall be abstract and both dataclasses frozen.
- **R2** (P7) When `create_crm_provider(settings)` is called with `crm_provider` `mock_http`, `memory` or `disabled` (any case, surrounding spaces ignored), the factory shall return `MockHttpCrmProvider` (base URL = `crm_base_url` without trailing `/`), `InMemoryCrmProvider` or `DisabledCrmProvider` respectively.
- **R3** (P7) If `crm_provider` holds any other value, then the factory shall raise `ValueError` whose message names the bad value and the three allowed values.
- **R4** (P7) When `MockHttpCrmProvider.find_contact` is asked for a phone the store knows, the provider shall send `GET /stores/{store}/customers?phone=` and then `GET /stores/{store}/call-outcomes?phone=`, and return a `CrmContact` mapped as in Contracts (`last_outcome` = `resolution_status` of the last listed outcome, `None` when the list is empty).
- **R5** (P7) If the customer lookup answers 404 (unknown store or unknown phone), then `find_contact` shall return `None` without sending the call-outcomes request.
- **R6** (P7) If either read request fails with a network error or timeout, answers any status other than 200 (other than the customer-lookup 404 of R5), or answers a body that is not JSON or lacks the fields in Contracts, then `find_contact` shall raise `CrmUnavailableError`.
- **R7** (P7) When `MockHttpCrmProvider.record_call_outcome` is called, the provider shall send `PUT /stores/{store}/call-outcomes/{call_id}` with body `{customer_phone, intent, resolution_status, summary}` and header `Idempotency-Key: crm:<call_id>`, and return `True` on 200/201; sending the same record again shall leave one CRM entry.
- **R8** (P7) If the write answers 404 or any other 4xx except 408 and 429, then `record_call_outcome` shall return `False` and raise nothing.
- **R9** (P7) If the write answers 408, 429, 5xx or any status not named in R7/R8 (other 2xx such as 202/204, 3xx, 1xx), or fails with a network error or timeout, then `record_call_outcome` shall raise `CrmUnavailableError`.
- **R10** (P7) The `MockHttpCrmProvider` shall send every request with a timeout: `read_timeout_seconds` (default 3.0) on both reads and `write_timeout_seconds` (default 5.0) on the write, both overridable in the constructor.
- **R11** (P7) While a phone is known only in another store, every provider shall answer as if it were unknown: `find_contact` returns `None` and `record_call_outcome` returns `False` (the store id is the tenant boundary).
- **R12** (P7) The `InMemoryCrmProvider` shall behave like the commerce-mock CRM: `add_contact` registers a contact per (store, phone); `record_call_outcome` keys records by `call_id` (a repeat replaces the record but keeps its original position, never duplicates) and returns `False` for an unknown (store, phone); `find_contact` fills `last_outcome` from the latest-first-recorded outcome of that phone; while `unavailable` is `True` both methods raise `CrmUnavailableError` (after the R15 blank-input check).
- **R13** (P7) The `DisabledCrmProvider` shall return `None` from `find_contact` and `False` from `record_call_outcome` and perform no I/O.
- **R14** (P7) The log records emitted by `shared.crm.*` loggers and the spans created by `shared/crm` code shall never contain a raw phone number, e-mail address or contact name (message, `extra`, span attributes); log records carry `tenant_id`, `store_id`, `call_id` (writes), `status_code` and `error_type` only.
- **R15** (P7) If `phone` or `store_id` is empty or blank, then `find_contact` shall return `None`, and if `store_id`, `record.customer_phone` or `record.call_id` is empty or blank, then `record_call_outcome` shall return `False`, in every provider, before any other check (including `unavailable`) and without sending a request.

## Decisions
- `find_contact` makes two requests (customer, then call-outcomes) — the customer body has no outcome or tag field (`services/commerce_mock/store_data.py:51-81`, `:247-253`), the outcomes live only behind `GET /stores/{s}/call-outcomes?phone=` (`services/commerce_mock/routes.py:163-167`); the second request is skipped on a 404 so an unknown caller costs one request — source: task brief, routes.py:123-131.
- `last_outcome` = `resolution_status` of the last item of `call_outcomes` — the list is oldest first (`store_data.py:287-293`), so the last item is the most recently first-recorded call; `resolution_status` is the field the agent can act on (one of resolved / unresolved / transferred / callback_scheduled / failed, `services/post_call_processor/analysis/base.py:21-25`) — source: `docs/CONTRACTS.md` "Post-call processing" A9.
- `tags` = `("loyalty:<loyalty_tier>",)` when the customer has a non-empty `loyalty_tier`, else `()` — the commerce-mock has no tags, `loyalty_tier` is its only segment field (`store_data.py:58`); the `loyalty:` prefix keeps the tag self-describing for the voice agent — source: notes; see Q2.
- Reads never retry and use a 3 s timeout — they run on the live path like `MockHttpCommerceProvider` (`shared/commerce/mock_http_provider.py:19`, `:89-100`); the caller (T12) degrades on `CrmUnavailableError`. httpx applies the 3 s separately to connect, write, read and pool, so one request can exceed 3 s; a hard total deadline for the live path is Q4.
- Write mapping, timeout (5 s) and `Idempotency-Key: crm:<call_id>` copied unchanged from `services/post_call_processor/crm/mock_http_updater.py:10-17,28,37-39,103-105` — keeps post-call behaviour identical when T11 switches over; retries of the write stay with the event retry path.
- A 200 answer with a malformed body raises `CrmUnavailableError` (not `None`) — `None` means "no such contact" and must not be reported for a broken CRM; same class as a 5xx because the caller's reaction (degrade / retry later) is the same.
- Read and write HTTP mapping differ on "other 4xx": read → `CrmUnavailableError` (like `shared/commerce/mock_http_provider.py:92-99`; a "not found" answer must not be invented), write → `False` (a resend can never succeed and would dead-letter the event, `mock_http_updater.py:13-16`).
- `tenant_id: UUID` is passed through for logs and trace attributes only; the store id (resolved by the caller from `tenant_integrations`, never from the caller/LLM) is the tenant boundary at the CRM — source: `shared/commerce/base.py:8-12`.
- Phones, e-mails and names are never logged or put on spans by `shared/crm` code (not even masked): nothing in the failure paths needs them — source: `.claude/rules/python-services.md`. Library telemetry is outside this promise: the process-wide `HTTPXClientInstrumentor` (`shared/telemetry/tracing.py:42`) records the full URL, including `?phone=`, on its own child span, as it already does for `MockHttpCommerceProvider`; httpx's own INFO "HTTP Request" log line is silenced to WARNING by `setup_logging` (`shared/telemetry/logging_setup.py:69-70`). See Q5.
- The in-memory fake returns `False` for an unknown (store, phone), unlike today's `InMemoryCrmUpdater` which always returns `True` (`services/post_call_processor/crm/in_memory_updater.py:13-15`) — it mirrors the commerce-mock answer (`services/commerce_mock/routes.py:153-155`), so tests see the real "customer not found" path; T11's tests must call `add_contact` first.
- Plain `httpx` (already pinned, `requirements.txt` `httpx==0.28.1`); no new dependency and no Settings field — T06 reuses `crm_provider` / `crm_base_url` (`shared/config.py:150-152`) — source: contracts.md "Settings".
- Blank `phone` / `store_id` / `call_id` short-circuit without HTTP and before the fake's `unavailable` flag — a blank store means the tenant has no CRM integration, a blank phone cannot match, a blank call id would change the endpoint (`PUT .../call-outcomes/` → redirect); no I/O means no outage can affect the answer.
- A name or e-mail that is present but not a string maps to `None` (not an error): the contact is still usable — `customer_id` is the only field whose absence makes the body unusable.
- File names follow `/add-provider` (`in_memory_provider.py`, `mock_http_provider.py`, `disabled_provider.py`); `url_segment` is reused from `shared/commerce/mock_http_provider.py:25-30` (shared → shared import is allowed).

## Contracts
`shared/crm/base.py` — used by T11 (post-call CRM handler) and T12 (`lookup_crm_contact` tool):
```python
class CrmUnavailableError(Exception):
    """The CRM could not be reached or answered unusably (timeout, network error, 408/429/5xx, bad body)."""

@dataclass(frozen=True)
class CrmContact:
    external_id: str              # commerce-mock customer_id, e.g. "CUST-1"
    name: str | None
    email: str | None             # raw; callers mask before showing/logging (T12 exposes email_masked)
    tags: tuple[str, ...]         # ("loyalty:gold",) or ()
    last_outcome: str | None      # resolution_status of the latest-first-recorded outcome, None if none

@dataclass(frozen=True)
class CallOutcomeRecord:          # same fields as services/post_call_processor/crm/base.py:18-26
    call_id: str
    customer_phone: str
    intent: str
    resolution_status: str
    summary: str

class CrmProvider(ABC):
    @abstractmethod
    async def find_contact(self, tenant_id: UUID, store_id: str, phone: str) -> CrmContact | None: ...
    @abstractmethod
    async def record_call_outcome(self, tenant_id: UUID, store_id: str, record: CallOutcomeRecord) -> bool: ...
        # True = saved or already saved; False = CRM does not know store/customer, or rejected the record permanently
```

`shared/crm/factory.py`:
```python
SUPPORTED_CRM_PROVIDERS = ("mock_http", "memory", "disabled")
def create_crm_provider(settings: Settings) -> CrmProvider
    # ValueError(f"Unknown CRM_PROVIDER '{value}', expected one of {SUPPORTED_CRM_PROVIDERS}")
```

`shared/crm/mock_http_provider.py`:
```python
CRM_READ_TIMEOUT_SECONDS = 3.0
CRM_WRITE_TIMEOUT_SECONDS = 5.0
RETRYABLE_CLIENT_ERRORS = (408, 429)
def build_crm_idempotency_key(call_id: str) -> str          # f"crm:{call_id}"
class MockHttpCrmProvider(CrmProvider):
    def __init__(self, base_url: str, read_timeout_seconds: float = CRM_READ_TIMEOUT_SECONDS,
                 write_timeout_seconds: float = CRM_WRITE_TIMEOUT_SECONDS,
                 transport: httpx.AsyncBaseTransport | None = None)   # transport: tests only
```
Commerce-mock seam (existing, unchanged, `services/commerce_mock/routes.py`):

| Call | Request | Answer → result |
|---|---|---|
| read 1 | `GET /stores/{url_segment(store)}/customers` params `{"phone": phone}` | 200 `{customer_id, name, phone, email, loyalty_tier, orders}` → continue · 404 → `None` · other status / network / timeout / body not a JSON object or missing string `customer_id` → `CrmUnavailableError` |
| read 2 | `GET /stores/{url_segment(store)}/call-outcomes` params `{"phone": phone}` | 200 `{"call_outcomes": [ {..., "resolution_status": str} ]}` → `last_outcome` · any other status / network / timeout / `call_outcomes` not a list / last item without string `resolution_status` → `CrmUnavailableError` |
| write | `PUT /stores/{url_segment(store)}/call-outcomes/{url_segment(call_id)}` body `{customer_phone, intent, resolution_status, summary}`, header `Idempotency-Key: crm:<call_id>` | 200/201 → `True` · 404 → `False` · other 4xx except 408/429 → `False` (warning log) · 408/429/5xx/network/timeout/any other status (202, 204, 3xx, 1xx) → `CrmUnavailableError` |

Mapping read 1 → `CrmContact`: `external_id=customer_id`, `name` / `email` = the field when it is a string, else `None`, `tags=("loyalty:"+tier,)` if `loyalty_tier` is a non-empty string else `()`.

`shared/crm/in_memory_provider.py`:
```python
class InMemoryCrmProvider(CrmProvider):
    def __init__(self):
        self.unavailable: bool = False                                       # True → both methods raise CrmUnavailableError
        self.contacts_by_store: dict[str, dict[str, CrmContact]] = {}        # store_id -> phone -> contact
        self.records_by_store: dict[str, dict[str, CallOutcomeRecord]] = {}  # store_id -> call_id -> record (insertion order kept on replace)
    def add_contact(self, store_id: str, phone: str, contact: CrmContact) -> None
```
`find_contact` returns the added contact with `last_outcome` replaced by the latest-first-recorded record's `resolution_status` for that phone when one exists (else the contact as added).

Log records (`get_logger(__name__)`, `extra` keys): `tenant_id` (str), `store_id`, `call_id` (writes only), `status_code` or `error_type`. Module-level `logger = get_logger(__name__)` and `tracer = get_tracer(__name__)` in `mock_http_provider.py` (tests swap `tracer`). Span names `crm.find_contact`, `crm.record_call_outcome`; span attributes `tenant_id`, `crm.store_id`, `call.id` (writes), `http.status_code`. No phone, e-mail or name in any `shared/crm` log record or span (R14).

## Changes
1. `docs/CONTRACTS.md` — append under "Commerce mock API" one line: `GET /stores/{store_id}/customers?phone=` and `GET /stores/{store_id}/call-outcomes?phone=` are also read on the live path by `shared/crm` `MockHttpCrmProvider.find_contact`; append to "Shared interfaces" a row `CRM provider | shared/crm/base.py::CrmProvider | create_crm_provider | MockHttpCrmProvider (commerce-mock customers + CRM API), InMemoryCrmProvider (tests), DisabledCrmProvider — replaces CrmUpdater when T11 lands` and to the signatures list `CrmProvider.find_contact(tenant_id, store_id, phone) -> CrmContact | None`, `.record_call_outcome(tenant_id, store_id, record) -> bool`; existing rows untouched (append-only).
2. `shared/crm/base.py` (new) — interface, dataclasses, error; docstring says why (one read+write CRM seam for live tool and post-call), modelled on `shared/commerce/base.py`.
3. `shared/crm/disabled_provider.py` (new) — null object, modelled on `services/post_call_processor/crm/disabled_updater.py`.
4. `shared/crm/in_memory_provider.py` (new) — dict-backed fake with `add_contact`, `unavailable`, store-scoped lookups, modelled on `shared/commerce/in_memory_provider.py`.
5. `shared/crm/mock_http_provider.py` (new) — two GETs + PUT per Contracts table, fresh `httpx.AsyncClient(timeout=..., transport=...)` per call, spans and PII-free logs, modelled on `services/post_call_processor/crm/mock_http_updater.py` and `shared/commerce/mock_http_provider.py`.
6. `shared/crm/factory.py` (new) — plain `if` branches, modelled on `services/post_call_processor/crm/factory.py`.
7. `shared/crm/__init__.py` (new) — package docstring listing the files + `__all__`, modelled on `shared/commerce/__init__.py`.
8. `tests/test_crm_provider.py` (new) — the Test plan rows; in-process commerce-mock via `httpx.ASGITransport` as in `tests/test_post_call_crm.py:74-79`; a small `class FakeCrmServer` (an `httpx.MockTransport` handler that records each request it receives and answers a scripted status/body) for status-code, timeout and request-shape rows; the module docstring says it covers the whole `shared/crm` package (one interface, five small modules), as `tests/test_post_call_crm.py` does for the old package.

## Edge cases
- **E1** Empty or blank phone / store id / call id → `None` / `False`, zero requests, even while the fake is `unavailable` (R15).
- **E2** The same record written twice (event redelivery, concurrent workers) → one CRM entry, both calls `True` (R7, R12).
- **E3** Phone belongs to the other demo tenant's store → `None` / `False` (R11).
- **E4** CRM down (connection refused) or slow (read timeout) → `CrmUnavailableError` (R6, R9).
- **E5** Customer lookup succeeds, outcomes lookup fails → `CrmUnavailableError`, never a contact with a silently empty `last_outcome` (R6).
- **E6** 200 with an HTML or non-object body, or without `customer_id` → `CrmUnavailableError` (R6).
- **E7** Customer with no recorded outcome → `last_outcome=None`; `loyalty_tier` missing, `""` or `null` → `tags=()`; non-string name/email → `None` (R4).
- **E8** Summary over the CRM limit (commerce-mock answers 422) → `False`, no exception, no retry (R8).
- **E9** Store id or call id with `/` or `..` → encoded by `url_segment`, never changes the endpoint (R4, R7).
- **E10** Stale read: a write that lands after `find_contact` read the outcomes is not reflected; acceptable, the next call reads it (R4).
- **E11** Rate limited (429) on the write → `CrmUnavailableError` so the event retries later (R9).
- **E12** Write answered 204 or a 307 redirect → `CrmUnavailableError`, never a silent `True` (R9).
- **E13** An outcome rewritten later (same call id) does not become the "latest": order is first-recorded (R4, R12).

## Test plan
TDD order: contracts and pure logic first, then implementations, then factory. All in `tests/test_crm_provider.py`, no Docker, no real network (`httpx.ASGITransport` over the commerce-mock router, or `FakeCrmServer` over `httpx.MockTransport`), async via `asyncio.run`. "Requests received" always means what `FakeCrmServer` recorded on the server side.
- **TP01** (R1) package exports the five names; instantiating `CrmProvider` raises `TypeError`; assigning to a `CrmContact` / `CallOutcomeRecord` field raises `FrozenInstanceError` · `tests/test_crm_provider.py`
- **TP02** (R2) `crm_provider` `mock_http` (with `crm_base_url="http://crm:8130/"`), `" Memory "`, `disabled` → `MockHttpCrmProvider` with `base_url == "http://crm:8130"`, `InMemoryCrmProvider`, `DisabledCrmProvider` · `tests/test_crm_provider.py`
- **TP03** (R3) `crm_provider="salesforce-typo"` → `ValueError` whose message contains `salesforce-typo`, `mock_http`, `memory` and `disabled` · `tests/test_crm_provider.py`
- **TP04** (R12, E13) in-memory: added contact is found with `last_outcome=None`; after records `call-1` resolved, `call-2` unresolved, then `call-1` again as `callback_scheduled`, `find_contact` returns `last_outcome == "unresolved"` · `tests/test_crm_provider.py`
- **TP05** (R12, E2) in-memory: writing `call-1` twice (second with `resolution_status="unresolved"`) returns `True` both times and leaves one record with the second status · `tests/test_crm_provider.py`
- **TP06** (R12, R11, E3) in-memory: record for a phone with no contact → `False` and nothing stored; a contact added to `acme-store` → `find_contact` on `globex-store` is `None` and a write there is `False` · `tests/test_crm_provider.py`
- **TP07** (R12, E4) in-memory with `unavailable=True` → both methods raise `CrmUnavailableError` · `tests/test_crm_provider.py`
- **TP08** (R13) disabled: `find_contact` → `None`, `record_call_outcome` → `False` · `tests/test_crm_provider.py`
- **TP09** (R4, E7) mock-HTTP against the in-process commerce-mock: Alice `+15550000001` in `acme-store` → `CrmContact("CUST-1", "Alice Johnson", "alice@example.com", ("loyalty:gold",), None)` · `tests/test_crm_provider.py`
- **TP23** (R4, E7) `FakeCrmServer` customer bodies with `loyalty_tier` missing / `""` / `null`, and with `name: 5, email: null`, plus an empty outcomes list → `tags == ()`, `name is None`, `email is None`, `last_outcome is None` (parametrized) · `tests/test_crm_provider.py`
- **TP10** (R4, R7, E13) mock-HTTP against the commerce-mock: write `call-1` resolved, `call-2` unresolved, then `call-1` again as `callback_scheduled` for Alice (all `True`), then `find_contact` → `last_outcome == "unresolved"` · `tests/test_crm_provider.py`
- **TP11** (R5) mock-HTTP over a `FakeCrmServer` that answers 404: unknown phone → `None` and the server received exactly one request, to `/customers` · `tests/test_crm_provider.py`
- **TP12** (R11, E3) mock-HTTP wrong tenant: Grace `+15550200001` via `acme-store` → `None`, a write for Grace in `acme-store` → `False` and the commerce-mock `list_call_outcomes("acme-store", ...)` stays empty; the same phone via `globex-store` → contact `GX-CUST-1` · `tests/test_crm_provider.py`
- **TP13** (R6, E4) mock-HTTP customer lookup answers 503 / raises `httpx.ConnectError` / raises `httpx.ReadTimeout` / answers 400 → `CrmUnavailableError` (parametrized) · `tests/test_crm_provider.py`
- **TP14** (R6, E5) mock-HTTP customer 200, then outcomes answering 500 / raising `httpx.ConnectError` / raising `httpx.ReadTimeout` → `CrmUnavailableError` (parametrized) · `tests/test_crm_provider.py`
- **TP15** (R6, E6) mock-HTTP customer 200 with raw text `<html>` (not JSON), JSON string `"<html>"`, `{}`, `[]` or `{"customer_id": 1}`; or outcomes 200 with `{"call_outcomes": "x"}` or `{"call_outcomes": [{"call_id": "c"}]}` (last item without string `resolution_status`) → `CrmUnavailableError` (parametrized) · `tests/test_crm_provider.py`
- **TP16** (R7, E2) mock-HTTP write of the same record twice → `True` both, commerce-mock lists one outcome for Alice; the request `FakeCrmServer` received has method `PUT`, path `/stores/acme-store/call-outcomes/call-1`, header `Idempotency-Key: crm:call-1` and the four body fields · `tests/test_crm_provider.py`
- **TP17** (R8, E8) mock-HTTP write answering 404 (unknown customer via commerce-mock), 422 (summary of 4001 chars via commerce-mock) and 400 (`MockTransport`) → `False`, no exception · `tests/test_crm_provider.py`
- **TP18** (R9, E4, E11, E12) mock-HTTP write answering 408 / 429 / 500 / 503 / 204 / 307, or raising `httpx.ConnectError` / `httpx.ReadTimeout` / `httpx.WriteTimeout` → `CrmUnavailableError` (parametrized) · `tests/test_crm_provider.py`
- **TP19** (R10) `FakeCrmServer` records `request.extensions["timeout"]["read"] == 3.0` on both GETs and `5.0` on the PUT; with `read_timeout_seconds=1.5, write_timeout_seconds=2.5` it sees 1.5 and 2.5 · `tests/test_crm_provider.py`
- **TP20** (R14) with `caplog` at DEBUG, a successful read and write, failing reads (503, `ConnectError`) and failing or rejected writes (503, 422) for Alice leave no record from a `shared.crm` logger (`record.name.startswith("shared.crm")`) whose message or `__dict__` values contain `5550000001`, `alice@example.com` or `Alice Johnson`, and the warning records carry `tenant_id` · `tests/test_crm_provider.py`
- **TP24** (R14) with a local OpenTelemetry SDK `TracerProvider` + `SimpleSpanProcessor(InMemorySpanExporter())` whose tracer is put on `shared.crm.mock_http_provider.tracer` via `monkeypatch.setattr` (no global provider change), the spans named `crm.find_contact` and `crm.record_call_outcome` from a successful read and write for Alice have attributes `tenant_id` and `crm.store_id`, and no attribute value contains `5550000001`, `alice@example.com` or `Alice Johnson` (library child spans excluded, see Q5) · `tests/test_crm_provider.py`
- **TP21** (R15, E1) phone `""` / `"   "`, store id `""` / `"   "`, or `record.call_id` `""` / `"  "` on mock-HTTP → `find_contact` `None`, `record_call_outcome` `False`, `FakeCrmServer` received zero requests; the same inputs on in-memory with `unavailable=True` return `None` / `False` without raising (parametrized) · `tests/test_crm_provider.py`
- **TP22** (R4, R7, E9) mock-HTTP write with call id `../admin` → the received `request.url.raw_path` is `b"/stores/acme-store/call-outcomes/..%2Fadmin"`; `find_contact` with store id `../x` → received `raw_path` starts with `b"/stores/..%2Fx/customers"` · `tests/test_crm_provider.py`

- **TP25** (R4, R12) Interleaved outcomes for two contacts in one store stay scoped to each phone, on both memory and HTTP providers · `tests/test_crm_provider.py`
- **TP26** (R11, R12) The same call id in two stores retains independent outcomes on memory and HTTP providers · `tests/test_crm_provider.py`
- **TP27** (R6) Customer found, outcomes 404 → `CrmUnavailableError` · `tests/test_crm_provider.py`
- **TP28** (R6) Outcomes invalid JSON, non-object root, scalar last item, non-string resolution → `CrmUnavailableError` · `tests/test_crm_provider.py`
- **TP29** (R6) Either read returning 204 or 307 → `CrmUnavailableError`, with no redirect request · `tests/test_crm_provider.py`

## Out of scope
- Switching the post-call CRM write from `services/post_call_processor/crm/` to `CrmProvider`, deleting the old package and its `CONTRACTS.md` row — T11.
- The in-call `lookup_crm_contact` tool, masking `email` for the agent, permission seed — T12 (migration 021).
- README §2 "Swappable systems" and `shared/README.md` table rows for `crm/` — T17 (docs pass, files not owned by T06).
- A real CRM adapter (HubSpot, Salesforce) and per-tenant CRM credentials — later feature; the package docstring says where it plugs in.
- Retries inside the provider — event retry (writes) and caller degrade (reads) own them.
- Moving gap G7 in `docs/ARCHITECTURE_REVIEW.md` (`:703-707`) — T17, after T12 adds the read tool.
- Stripping `?phone=` from the automatic httpx client spans — `shared/telemetry` is not owned by T06 (Q5).

## Open questions
- **Q1** When the customer lookup succeeds but the outcomes lookup fails, should `find_contact` return the contact with `last_outcome=None` instead of raising? — default: raise `CrmUnavailableError` (no silently wrong "no previous outcome") — blocks: nothing (R6 written with the default).
- **Q2** Tag format for `loyalty_tier` — default: `"loyalty:<tier>"` — blocks: nothing (T12 passes tags through unchanged).
- **Q3** contracts.md fixes `tenant_id: UUID` while today's `CrmUpdater` takes `str` (`services/post_call_processor/crm/base.py:33`) — default: keep `UUID` per contracts.md; T11 converts at its call site — blocks: nothing in T06.
- **Q4** Does the live-path read need a hard total deadline (e.g. `asyncio.timeout(6)` around both requests) beyond the per-phase httpx timeout? — default: no; T12 can wrap the call if it needs one — blocks: nothing.
- **Q5** The process-wide `HTTPXClientInstrumentor` puts the full URL (with `?phone=`) on its automatic span, already true for the commerce provider — default: accept in T06 and have T17 record it as a known limitation in `docs/ARCHITECTURE_REVIEW.md`; a request hook that strips query strings belongs in `shared/telemetry/tracing.py` (not owned here) — blocks: nothing.

## Verification
Run from the worktree root with the main checkout's venv (`.claude/CLAUDE.md` § Verify, § Worktree setup). No service runtime changes (no caller is wired), so `docker compose` and `scripts/demo_call.py` are not run for this spec.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-06
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_crm_provider.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-06 e71dc9bd72e7a9bc3449143923c7fff99fe753f6
```
