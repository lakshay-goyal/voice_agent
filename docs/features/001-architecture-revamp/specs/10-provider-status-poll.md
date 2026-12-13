# Spec 10 — Provider status poll

Feature: 001-architecture-revamp · Task: T10 · Tier: deep · P: P4 · Depends: T05

## Problem
`reconcile_calls` decides by timeout alone (`services/call_dispatcher/reconciliation.py:176-177`: "A provider status check
per call could be added here"): a 61-minute conversation is failed as silent, and a call whose `call.ended` webhook was
lost is failed instead of ended (F19). The voice provider interface cannot ask for a call's status
(`voice_providers/base.py:46-57`), and the simulator has no `GET /calls/{id}` (`voice_simulator/routes.py:92-96`). When
this task is done, `VoiceProvider.get_call_status` exists for the simulator and Vapi, and — with
`provider_status_poll_enabled` — `reconcile_calls` reads its candidates without locks, asks the provider about each one
with no transaction open, and then, per call in a short re-checking transaction, gives live calls a new timeout window,
emits `call.ended` for calls the provider says ended, and keeps T05's timeout behaviour when the provider does not know
the call or cannot answer.

## Requirements
- **R1** (P4) The `VoiceProvider` interface shall declare `async get_call_status(provider_call_id) -> ProviderCallStatus | None`,
  where `None` means the provider answered 404 (does not know the id), and implementations shall raise
  `VoiceProviderUnavailableError` for a timeout (including a 5 s total deadline per call), network error, 5xx, any other
  non-200 status, or a 200 body that is not a JSON object whose `id` is a string and whose `status` is a string or absent.
- **R2** (P4) When `GET /calls/{provider_call_id}` names a call in the simulator's registry, the voice simulator shall answer
  `200 {"id", "status", "endedReason": null, "startedAt", "endedAt": null, "metadata"}` with `startedAt` the session's
  creation time (ISO 8601) when the status is `in-progress`, `forwarding` or `ended`, else `null`; an unknown id answers `404`.
- **R3** (P4) When `SimulatorVoiceProvider.get_call_status` is called, the provider shall `GET {simulator_url}/calls/{id}`
  and map the answer by R1, returning `ProviderCallStatus(id, status or "unknown", endedReason, startedAt, endedAt)` on 200.
- **R4** (P4) When `VapiVoiceProvider.get_call_status` is called, the provider shall `GET {vapi_base_url}/call/{id}` with the
  Bearer key and map the answer by R1, returning `ProviderCallStatus(id, status or "unknown", endedReason, startedAt,
  endedAt)` with timestamps parsed by `parse_provider_timestamp` on 200.
- **R5** (P4) The `classify_provider_status` function shall return `active` for `scheduled`, `queued`, `ringing`,
  `in-progress`, `forwarding`; `ended` for `ended`; `unknown` for `None` or any other status.
- **R6** (P4) While `provider_status_poll_enabled` is true, when `reconcile_calls` runs, the dispatcher shall first read
  the silent-call candidates (T05's `fail_calls_missing_webhooks` rule) and the missing-report candidates (T05's
  `mark_reports_missing` rule) with plain reads that open no transaction and take no row lock, then poll the provider,
  one call after another, for each candidate that has a `provider_call_id` while no transaction is open, and only then act
  on each candidate in its own short transaction.
- **R7** (P4) When the provider says a candidate (silent or missing-report) is `active`, the dispatcher shall set only
  that call's `updated_at = now()` — if its status is still the one read — and save no event, so the call gets a new
  timeout window and is not polled again before that window passes.
- **R8** (P4) When the provider says a silent-call candidate `ended`, the dispatcher shall, in one transaction, lock the call
  if it is still `queued`, `ringing`, `in_progress` or `forwarding`, insert the inbox marker
  `call-event:<call id>:call.ended` (provider `vapi`, the call's tenant) and, only when the marker is new, save
  `call.ended {provider_call_id, ended_reason, ended_at}` with `ended_at` = the provider end time converted to UTC, else
  the poll time in UTC, `source_service` = the dispatcher's service name and `correlation_id` = call id; it shall not fail
  the call.
- **R9** (P4) If the `call.ended` marker already exists (the API sent `call.ended` meanwhile) or the call is no longer in a
  live status (or its row is locked), then the dispatcher shall save no `call.ended` and not fail the call in this run.
- **R10** (P4) When a silent-call candidate has no `provider_call_id`, or the poll is `unknown` or `unavailable`, the
  dispatcher shall fail it exactly as T05 does (`status='failed'`, `ended_reason='missed_webhook_timeout'`,
  `call.failed {reason, call_job_id, provider_call_id}`), re-checking T05's rule for that one tenant and call under
  `FOR UPDATE SKIP LOCKED`.
- **R11** (P4) When a missing-report candidate's poll is `ended`, `unknown` or `unavailable`, or it has no
  `provider_call_id`, the dispatcher shall mark it and save `call.report.missing` exactly as T05 does, re-checking T05's
  rule for that one tenant and call.
- **R12** (P4) If the fail or mark re-check finds the row no longer matching T05's rule (status moved, report saved,
  marker present, already marked, row locked), or the R7 touch finds the status changed, then the dispatcher shall change
  nothing and save no event for that candidate; the `emit_ended` action re-checks only the live status, the row lock and
  the marker (R8, R9).
- **R13** (P4) The dispatcher shall start no poll after `PROVIDER_POLLS_PER_RUN` (25) polls or once
  `time.monotonic()` minus the start of the poll phase is `>= PROVIDER_POLL_BUDGET_SECONDS` (20 s); candidates are polled
  alternately from the silent list and the missing-report list (each oldest `updated_at` first), and a candidate left
  unpolled gets no action in this run.
- **R14** (P4) The dispatcher shall count each poll on `call_dispatcher_provider_status_polls_total{provider, result}`
  (result `active`, `ended`, `unknown`, `unavailable`; counted by `poll_call_status`) and each candidate with a provider id
  left unpolled by R13 as `result="deferred"` (counted by the reconciler, `provider = self.voice_provider.name`), and count
  each saved `call.ended` on `call_dispatcher_repairs_total{job="reconcile_calls", action="provider_ended"}`.
- **R15** (P4) While `provider_status_poll_enabled` is false, `reconcile_calls` shall behave exactly as T05 (one
  transaction, bulk `fail_calls_missing_webhooks` + `mark_reports_missing`, no provider call).
- **R16** (P4) The `reconcile_calls` method shall return the number of calls failed plus reports marked missing plus
  `call.ended` events saved in the run.
- **R17** (P4) The `Settings` shall have `provider_status_poll_enabled: bool = True` (env `PROVIDER_STATUS_POLL_ENABLED`).
- **R18** (P4) The per-call SQL (`fail_calls_missing_webhooks` / `mark_reports_missing` with `tenant_id` + `call_id`,
  `insert_provider_ended_marker`, `touch_active_call`) shall filter by `tenant_id`, so a call id with another tenant's id
  changes nothing.
- **R19** (P4) If a database error occurs while acting on a candidate, then the dispatcher shall let it propagate (route
  500, scheduler run recorded failed); actions committed earlier in the run stay committed.

## Decisions
- No network I/O while a row lock or transaction is held: candidates are read on the pool, polls run outside any
  transaction, each action re-checks under a lock in its own transaction — source: task brief; reference
  `reconcile_one_dial` (`reconciliation.py:76-88`).
- One SQL rule, two uses: `call_repository.py` keeps T05's silent-call and missing-report WHERE clauses as module-level
  constant strings (plain constants joined with `+`, no f-strings, no caller input) shared by the bulk UPDATE, the new
  candidate SELECT and the per-call re-check, so the copies cannot drift; the bulk functions gain optional keyword
  filters `tenant_id`, `call_id` (default `None` = today's behaviour; facade call unchanged) — source: spec 05 Contracts.
- New candidate reads, the marker insert and the touch are module functions in `call_repository.py` called directly by
  the reconciler, because the `DispatchRepository` facade (`repository.py`) is not owned by T10 in wave 2 — source:
  `.claude/CLAUDE.md` "New queries are module functions in the owning repository"; Q1.
- A provider-`active` call gets `updated_at = now()` (status untouched): this restarts its silence / grace window exactly
  like the API's `ringing` write restarts the silent-call timeout (`docs/CONTRACTS.md:133`), so long live calls cost one
  poll per window instead of starving newer candidates every run — source: spec review finding (unbounded starvation).
- The dispatcher writes the same `call-event:<id>:call.ended` marker the API writes (provider `vapi`, `message_type`
  `call.ended`, the call's `tenant_id`) in the transaction that saves `call.ended`; the global `UNIQUE (provider,
  provider_event_key)` makes "API first" and "dispatcher first" both produce exactly one `call.ended` — source:
  decisions.md OPEN default (T10 `call.ended` producer); `001_initial_schema.sql:153-161`; `call_envelope.py:184-209`.
- The dispatcher never writes `calls.status` for a provider-ended call; the lifecycle moves it to `ended` (and ignores a
  late `call.ended` for a call already past `ended`, `call_lifecycle/consumer.py:123-136`) and T05's report-missing path
  finalizes it — source: decisions.md "Lifecycle stays the only writer of final call status".
- Provider `unknown` / `unavailable` keeps today's timeout outcome: the poll may only make the reconciler more patient or
  turn a failure into an end, never fail more calls than today — source: P4.
- Bounds: sequential polls, 25 per run, 20 s phase budget, each poll capped by `asyncio.timeout(5)` inside the provider
  (httpx's `timeout=5` is per phase, not total); worst case ≈ 25 s, inside the scheduler's 30 s HTTP timeout
  (`http_job.py:18`). Alternating the two lists reserves half the polls for missing-report candidates.
- Malformed provider answers become `VoiceProviderUnavailableError` (checked with `isinstance`), the only exception the
  poll helper catches, so one odd answer cannot stop a run; DB errors propagate (R19) — source:
  `.claude/rules/python-services.md` "feature code catches the specific exception".
- A missing `status` in a 200 body becomes `"unknown"` for both providers (one rule, one metric label).
- The poll helper and its counter live in `voice_providers/status_poll.py` (T10-owned folder); `call_dispatcher/metrics.py`
  is not owned; `provider_ended` reuses the existing `REPAIRS` counter (new label value only) — Q5.
- Providers take an optional `transport: httpx.AsyncBaseTransport | None = None` (passed to every `AsyncClient`) so tests
  use `httpx.MockTransport` / `httpx.ASGITransport` without network — source: `.claude/rules/tests.md` "no real network".

## Contracts
Voice provider interface (`services/call_dispatcher/voice_providers/base.py`; implementations simulator, vapi; caller
`voice_providers/status_poll.py`):
```python
@dataclass(frozen=True)
class ProviderCallStatus:
    """The provider's view of one call."""
    provider_call_id: str
    status: str                    # provider wording: queued | ringing | in-progress | forwarding | ended | scheduled | unknown | ...
    ended_reason: str | None
    started_at: datetime | None    # timezone-aware
    ended_at: datetime | None

class VoiceProviderUnavailableError(Exception):
    """The provider could not answer: timeout, network error, non-200/404 status or malformed body."""

class VoiceProvider(ABC):
    @abstractmethod
    async def get_call_status(self, provider_call_id: str) -> ProviderCallStatus | None:
        """None = the provider answered 404 for this id."""

def parse_provider_timestamp(value: object) -> datetime | None
    # ISO 8601 string ("Z" -> +00:00); naive -> UTC; offset kept; None / not a string / unparsable -> None
def provider_call_status_from_body(body: object) -> ProviderCallStatus
    # shared by both providers: body must be a dict with str "id"; "status" str or absent ("unknown"); endedReason str|None
    # (other types -> None); anything else -> VoiceProviderUnavailableError
```
Simulator HTTP (`services/voice_simulator/routes.py` + `call_registry.py`; caller `SimulatorVoiceProvider`):
```
GET /calls/{provider_call_id}
  200 {"id": str, "status": "queued"|"ringing"|"in-progress"|"forwarding"|"ended",
       "endedReason": null, "startedAt": "<ISO 8601>"|null, "endedAt": null, "metadata": {...}}
  404 {"detail": "Call not found"}
def describe_call_status(call_session: CallSession) -> dict   # call_registry.py; startedAt only for in-progress|forwarding|ended
```
Providers:
```python
STATUS_TIMEOUT_SECONDS = 5    # both providers: httpx timeout=5 AND asyncio.timeout(5) around the request
SimulatorVoiceProvider(simulator_url: str, transport: httpx.AsyncBaseTransport | None = None)
    get_call_status: GET {simulator_url}/calls/{id}
VapiVoiceProvider(base_url, api_key, default_phone_number_id, transport: httpx.AsyncBaseTransport | None = None)
    get_call_status: GET {base_url}/call/{id}, header Authorization: Bearer <api_key>
# both: 200 -> provider_call_status_from_body(response.json()); 404 -> None;
#       TimeoutError / httpx.HTTPError / other status / ValueError (bad JSON) -> VoiceProviderUnavailableError
# factory.py unchanged (transport stays None)
```
Poll helper (`services/call_dispatcher/voice_providers/status_poll.py`, new; caller `reconciliation.py`):
```python
ACTIVE_PROVIDER_STATUSES = frozenset({"scheduled", "queued", "ringing", "in-progress", "forwarding"})
ENDED_PROVIDER_STATUS = "ended"
POLL_ACTIVE, POLL_ENDED, POLL_UNKNOWN, POLL_UNAVAILABLE, POLL_DEFERRED = "active", "ended", "unknown", "unavailable", "deferred"
PROVIDER_STATUS_POLLS = Counter("call_dispatcher_provider_status_polls_total",
    "reconcile_calls provider status polls by result", ["provider", "result"])

@dataclass(frozen=True)
class PollResult:
    kind: str                              # POLL_ACTIVE | POLL_ENDED | POLL_UNKNOWN | POLL_UNAVAILABLE
    status: ProviderCallStatus | None

def classify_provider_status(status: ProviderCallStatus | None) -> str
async def poll_call_status(provider: VoiceProvider, provider_call_id: str) -> PollResult
    # catches VoiceProviderUnavailableError only -> POLL_UNAVAILABLE; counts PROVIDER_STATUS_POLLS{provider.name, kind}
```
Reconciler (`services/call_dispatcher/reconciliation.py`):
```python
PROVIDER_POLLS_PER_RUN = 25
PROVIDER_POLL_BUDGET_SECONDS = 20.0
PROVIDER_ENDED_ACTION = "provider_ended"          # REPAIRS action label
ACTION_FAIL, ACTION_TOUCH, ACTION_SKIP, ACTION_EMIT_ENDED, ACTION_MARK_REPORT_MISSING = (
    "fail", "touch", "skip", "emit_ended", "mark_report_missing")

def decide_silent_call_action(poll_kind: str | None) -> str
    # None (no provider id), unknown, unavailable -> fail; active -> touch; ended -> emit_ended; deferred -> skip
def decide_missing_report_action(poll_kind: str | None) -> str
    # active -> touch; deferred -> skip; None, ended, unknown, unavailable -> mark_report_missing

async def reconcile_calls(self) -> int
    # flag off -> T05 body unchanged (private _reconcile_calls_by_timeout)
    # flag on  -> 1. silent = call_repository.find_calls_missing_webhooks(self.database, waiting, in_progress, ROWS_PER_RUN)
    #               report = call_repository.find_reports_missing(self.database, report_grace_minutes, ROWS_PER_RUN)
    #             2. poll (no transaction), alternating lists, bounded by R13; unpolled with provider id -> deferred
    #             3. per candidate, decide; act in its own `async with self.database.transaction()`:
    #                fail       -> call_repository.fail_calls_missing_webhooks(conn, waiting, in_progress,
    #                              MISSED_WEBHOOK_REASON, 1, tenant_id=..., call_id=...) -> call.failed (T05 payload)
    #                mark       -> call_repository.mark_reports_missing(conn, grace, 1, tenant_id=..., call_id=...)
    #                              -> call.report.missing (T05 payload)
    #                emit_ended -> call_repository.insert_provider_ended_marker(tenant_id, conn, call_id, raw) -> call.ended
    #                touch      -> call_repository.touch_active_call(tenant_id, conn, call_id, status_read)
    #             returns failed + marked + ended
```
Dispatcher SQL (`services/call_dispatcher/call_repository.py`; every per-call query has `tenant_id` in its WHERE):
```python
async def find_calls_missing_webhooks(database, waiting_minutes: int, in_progress_minutes: int, limit: int) -> list[dict]
    # SELECT calls.id, calls.tenant_id, calls.call_job_id, calls.provider_call_id, calls.status
    # FROM calls <shared T05 silent-call joins + WHERE constant> ORDER BY calls.updated_at LIMIT $3   (no FOR UPDATE)
async def fail_calls_missing_webhooks(connection, waiting_minutes, in_progress_minutes, reason, limit,
                                      tenant_id: UUID | str | None = None, call_id: UUID | str | None = None) -> list[dict]
    # inner SELECT adds: AND ($5::uuid IS NULL OR calls.tenant_id = $5::uuid) AND ($6::uuid IS NULL OR calls.id = $6::uuid)
async def find_reports_missing(database, grace_minutes: int, limit: int) -> list[dict]
    # SELECT id, tenant_id, call_job_id, provider_call_id, status FROM calls <shared T05 missing-report WHERE constant>
    # ORDER BY updated_at LIMIT $2   (no FOR UPDATE)
async def mark_reports_missing(connection, grace_minutes, limit,
                               tenant_id: UUID | str | None = None, call_id: UUID | str | None = None) -> list[dict]
    # inner SELECT adds: AND ($3::uuid IS NULL OR calls.tenant_id = $3::uuid) AND ($4::uuid IS NULL OR calls.id = $4::uuid)
async def insert_provider_ended_marker(tenant_id, connection, call_id, raw_payload: dict) -> bool
    # WITH live_call AS (SELECT id, tenant_id FROM calls WHERE tenant_id = $1 AND id = $2
    #                    AND status IN ('queued','ringing','in_progress','forwarding') FOR UPDATE SKIP LOCKED)
    # INSERT INTO inbox_events (provider, provider_event_key, message_type, raw_payload, tenant_id)
    # SELECT 'vapi', 'call-event:' || live_call.id::text || ':call.ended', 'call.ended', $3::jsonb, live_call.tenant_id
    # FROM live_call ON CONFLICT (provider, provider_event_key) DO NOTHING RETURNING id      -> True when a row came back
async def touch_active_call(tenant_id, connection, call_id, expected_status: str) -> bool
    # UPDATE calls SET updated_at = now() WHERE tenant_id = $1 AND id = $2 AND status = $3   -> True when 1 row
# marker raw_payload: {"source": "provider_status_poll", "provider_call_id", "status": "ended", "ended_reason", "ended_at"}
```
Event `call.ended` from the dispatcher (consumer call-lifecycle, unchanged handler):
```python
self.events.new_event(EventType.CALL_ENDED, tenant_id, call_id, call_id,
    {"provider_call_id": str, "ended_reason": str | None,
     "ended_at": (status.ended_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()})
    # source_service = settings.service_name
```
Settings (`shared/config.py`, appended block) and `.env.example` (`# Provider status poll (T10)` +
`PROVIDER_STATUS_POLL_ENABLED=true`):
```python
# --- provider status poll (001-architecture-revamp T10) ---
# reconcile_calls asks the voice provider before failing a silent call or marking a report missing
provider_status_poll_enabled: bool = True
```
`docs/CONTRACTS.md` appended section "Provider status poll (001-architecture-revamp T10)": `VoiceProvider.get_call_status`
+ `ProviderCallStatus` + `VoiceProviderUnavailableError` (amends the Voice interface row `:146`); simulator
`GET /calls/{provider_call_id}` (amends "Voice simulator API" `:205-210`); `reconcile_calls` with the poll (amends the
job row `:240`): active → new timeout window (`updated_at`), ended → dispatcher `call.ended` + marker, unknown /
unavailable → T05 timeout behaviour, bounds and metric; `call.ended` producer also "call-dispatcher (provider poll)"
(amends `:81`, `:134`); setting `PROVIDER_STATUS_POLL_ENABLED`. No migration, no new event type.

## Changes
1. `docs/CONTRACTS.md` — append the T10 section above (no migration row).
2. `shared/config.py` — append the T10 settings block.
3. `.env.example` — append `# Provider status poll (T10)` + `PROVIDER_STATUS_POLL_ENABLED=true`.
4. `services/call_dispatcher/voice_providers/base.py` — `ProviderCallStatus`, `VoiceProviderUnavailableError`,
   `parse_provider_timestamp`, `provider_call_status_from_body`, abstract `get_call_status`; docstring mentions the poll.
5. `services/call_dispatcher/voice_providers/simulator_provider.py` — `transport` parameter, `STATUS_TIMEOUT_SECONDS`,
   `get_call_status`.
6. `services/call_dispatcher/voice_providers/vapi_provider.py` — `transport` parameter, `STATUS_TIMEOUT_SECONDS`,
   `get_call_status`; docstring adds `GET /call/{id}`.
7. `services/call_dispatcher/voice_providers/status_poll.py` (new) — per Contracts.
8. `services/voice_simulator/call_registry.py` — `describe_call_status`.
9. `services/voice_simulator/routes.py` — `GET /calls/{provider_call_id}` (registered after `GET /calls`).
10. `services/call_dispatcher/call_repository.py` — shared WHERE constants; `find_calls_missing_webhooks`,
    `find_reports_missing`, `insert_provider_ended_marker`, `touch_active_call`; optional `tenant_id` / `call_id` filters on
    `fail_calls_missing_webhooks` and `mark_reports_missing`; docstrings.
11. `services/call_dispatcher/reconciliation.py` — constants, `decide_*` functions, `reconcile_calls` split into the
    flag-off body (T05, unchanged) and the poll path per Contracts; module docstring item 3 and the method docstring.
12. `tests/test_voice_provider_base.py` (new) — TP01-TP02, pure.
13. `tests/test_provider_status_poll.py` (new) — TP03-TP04, fakes (`name = "fake"`), no Docker.
14. `tests/test_voice_simulator_routes.py` (new) — TP05-TP06, `FastAPI()` + `routes.router` + `app.state.call_registry`
    / `app.state.webhook_client` set by hand as in `tests/test_simulator_idempotency.py:14-27`, no Docker.
15. `tests/test_simulator_voice_provider.py` (new) — TP07-TP08, `httpx.ASGITransport` over that hand-built app /
    `httpx.MockTransport`, no Docker.
16. `tests/test_vapi_voice_provider.py` (new) — TP09-TP10, `httpx.MockTransport`, no Docker.
17. `tests/test_call_repository.py` (T05's file; add rows) — TP11-TP15, Postgres. Harness: one connection from
    `database.pool.acquire()` inside an outer transaction rolled back at the end; a `SavepointDatabase` test class whose
    `fetch` / `fetchrow` / `fetchval` / `execute` run on that connection (seeing its uncommitted rows) without changing a
    counter, and whose `transaction()` opens a savepoint and increments `open_transactions` while open; `find_*` receive the
    `SavepointDatabase`; `limit=100000`; provider ids `t10-<uuid>`; assertions only on the test's own rows.
18. `tests/test_dispatch_reconciliation.py` (T05's file) — spec 05's TP13-TP15 build `Settings(..., provider_status_poll_enabled=False)`
    (they now prove the flag-off path, R15); add TP16-TP25 (no Docker: the `call_repository` functions monkeypatched on
    `services.call_dispatcher.reconciliation.call_repository` with small fakes keeping their own row state and able to
    answer "no longer matching" / raise; a `FakeDatabase` counting open transactions; a `FakeVoiceProvider` (`name = "fake"`)
    with per-id answers that records the open-transaction count at each poll) and TP26-TP30 (Postgres, same harness as
    item 17 plus real `DispatchEvents`; `ROWS_PER_RUN` and `PROVIDER_POLLS_PER_RUN` monkeypatched to 100000 so stale dev
    rows cannot crowd out the test's rows; the fake answers `None` for ids it does not know; optional `on_poll` coroutine
    runs SQL on the test connection during a poll to stage races). See Q6.

## Edge cases
- **E1** Long live conversation (provider `in-progress`) older than 60 min → not failed, new 60-min window (R7).
- **E2** `call.ended` webhook lost, provider says `ended` → dispatcher `call.ended`, lifecycle ends it, T05 finalizes later (R8).
- **E3** API delivers `call.ended` between the poll and the action → marker conflict, one `call.ended` total (R9).
- **E4** Lifecycle catches up between read and action (status moved / report saved) → no action (R12).
- **E5** Provider down / timeout / 5xx / malformed body → timeout behaviour + `unavailable` counted (R1, R10, R11, R14).
- **E6** Provider does not know the call: 404 → `unknown`; other 4xx (Vapi may answer 400 for a foreign id format) →
  `unavailable`; both → timeout behaviour (R10).
- **E7** Candidate without `provider_call_id` (job no longer dialing) → no poll, timeout behaviour (R10, R11).
- **E8** More candidates than the poll bound, or the budget used up → the rest wait for the next run (R13).
- **E9** Two reconcile runs at once / row locked by the lifecycle → re-check returns nothing, no action (R12, R9).
- **E10** Wrong tenant id with a call id → no row changed, no marker (R18).
- **E11** Missing-report candidate the provider still reports `in-progress` → not marked, new grace window (R7).
- **E12** Provider status we do not know (e.g. `"paused"`) → `unknown` → timeout behaviour (R5, R10).
- **E13** Poll disabled → T05 behaviour, no provider traffic (R15).
- **E14** Vapi timestamp `"2026-11-30T10:01:35.000Z"`, `+02:00` offset, missing or garbage → aware datetime / `None`;
  `call.ended.ended_at` always UTC (R4, R8).
- **E15** DB error on the second candidate's action → run raises; the first candidate's change stays committed (R19).

## Test plan
TDD order: contracts and pure logic first, then service, then entry point. One row = one test.
- **TP01** (R4, E14) `parse_provider_timestamp`: `"2026-11-30T10:01:35.000Z"` → `datetime(2026,11,30,10,1,35, tzinfo=UTC)`; `"2026-11-30T10:01:35+02:00"` keeps its offset; `"2026-11-30T10:01:35"` → UTC; `None`, `""`, `"garbage"`, `123` → `None` · `tests/test_voice_provider_base.py`
- **TP02** (R1, E5) `provider_call_status_from_body`: a list, a string, `{"status": "ended"}` (no id), `{"id": 5, "status": "ended"}`, `{"id": "a", "status": 7}` → `VoiceProviderUnavailableError`; `{"id": "a"}` → status `"unknown"`; `{"id": "a", "status": "ended", "endedReason": 3}` → `ended_reason` None · `tests/test_voice_provider_base.py`
- **TP03** (R5, E12) `classify_provider_status`: `scheduled`, `queued`, `ringing`, `in-progress`, `forwarding` → `active`; `ended` → `ended`; `paused`, `unknown`, `None` → `unknown` · `tests/test_provider_status_poll.py`
- **TP04** (R1, R14) `poll_call_status` with fakes: answer `in-progress` → `PollResult("active", status)` and `polls_total{provider="fake",result="active"}` +1; answer `None` → `unknown` +1; raises `VoiceProviderUnavailableError` → `unavailable` +1, no exception escapes; raises `RuntimeError` → it propagates · `tests/test_provider_status_poll.py`
- **TP05** (R2) Hand-built simulator app with a registered outbound `CallSession` in status `in-progress`: `GET /calls/<id>` → 200 with exactly the keys `id, status, endedReason, startedAt, endedAt, metadata`, `startedAt` = the session's `started_at` ISO string, `endedReason` / `endedAt` `null`; the same session in status `ringing` → `startedAt` `null` · `tests/test_voice_simulator_routes.py`
- **TP06** (R2) `GET /calls/sim-unknown` → 404 `{"detail": "Call not found"}`; regression guard: `GET /calls?dial_idempotency_key=<key>` still answers `{"calls": [{id, status, metadata}]}` · `tests/test_voice_simulator_routes.py`
- **TP07** (R3) `SimulatorVoiceProvider("http://sim", transport=httpx.ASGITransport(app))` over the hand-built app with a session in status `ended` → `ProviderCallStatus(id, "ended", None, <started_at>, None)`; unknown id → `None` · `tests/test_simulator_voice_provider.py`
- **TP08** (R1, R3, E5) `httpx.MockTransport`: 503 → `VoiceProviderUnavailableError`; handler raising `httpx.ConnectTimeout` → same; 200 with body `"not json"` → same; 401 → same; the request's `extensions["timeout"]["read"]` seen by the handler is 5 · `tests/test_simulator_voice_provider.py`
- **TP09** (R4, E14) Vapi `httpx.MockTransport` that checks `GET /call/abc-1` and `Authorization: Bearer key-1` and answers `{"id": "abc-1", "status": "ended", "endedReason": "customer-ended-call", "startedAt": "2026-11-30T10:00:00.000Z", "endedAt": "2026-11-30T10:01:35.000Z"}` → `ProviderCallStatus("abc-1", "ended", "customer-ended-call", 10:00:00Z, 10:01:35Z)`; request timeout extension `read` is 5 · `tests/test_vapi_voice_provider.py`
- **TP10** (R1, R4, E5, E6) Vapi: 404 → `None`; 400 → `VoiceProviderUnavailableError`; 500 → same; handler raising `httpx.ReadTimeout` → same; 200 with a JSON list → same; 200 with `"status": 7` → same; a handler that sleeps 6 s (async) → same within ~5 s (total deadline) · `tests/test_vapi_voice_provider.py`
- **TP11** (R6) `find_calls_missing_webhooks(savepoint_db, 10, 60, 100000)` returns: acme `ringing` call with provider id, no markers, 11 min old (with `status` and provider id); `forwarding` call 61 min old; and not: the ringing call once it has a `call.ended` marker, an `in_progress` call 30 min old, an `ended` call 2 h old, a `ringing` call with a `call_reports` row, a `queued` call without provider id whose job is `dialing`; the rows are unchanged afterwards · `tests/test_call_repository.py`
- **TP12** (R10, R12, R18, E10) Two matching silent acme calls A and B: `fail_calls_missing_webhooks(conn, 10, 60, "missed_webhook_timeout", 1, tenant_id=acme, call_id=A)` → only A, A `failed`, B unchanged; `tenant_id=globex, call_id=B` → `[]`, B unchanged; `call_id=B` after B moved to `ended` → `[]` · `tests/test_call_repository.py`
- **TP13** (R11, R12, R18) `find_reports_missing(savepoint_db, 10, 100000)` returns an acme `ended` call 11 min old without report (with `provider_call_id`), not one with `report_missing_at` set, not one 5 min old; `mark_reports_missing(conn, 10, 1, tenant_id=acme, call_id=it)` marks only it; a second such call stays unmarked; `tenant_id=globex` → `[]`; after a `call_reports` row is added for the second call → `[]` · `tests/test_call_repository.py`
- **TP14** (R8, R9, R18) `insert_provider_ended_marker(acme, conn, live_call, raw)` → True and one `inbox_events` row (provider `vapi`, key equal to `build_call_event_key(id, "call.ended")`, message_type `call.ended`, tenant acme, `raw_payload` read back as the same dict); again → False (still one row); for a `finalized` call → False, no row; `globex` → False, no row · `tests/test_call_repository.py`
- **TP15** (R7, R18) `touch_active_call(acme, conn, call, "in_progress")` on an `in_progress` call 61 min old → True, `updated_at` within 5 s of `now()`, status unchanged; with `expected_status="ringing"` → False, `updated_at` unchanged; `globex` → False · `tests/test_call_repository.py`
- **TP16** (R6, R7, R14, E1) No Docker: one silent candidate `in_progress` 61 min, provider answers `in-progress` → the poll saw 0 open transactions; the fake call is still `in_progress` with a fresh `updated_at`; no outbox event; return 0; `polls_total{fake, active}` +1 · `tests/test_dispatch_reconciliation.py`
- **TP17** (R10, R14, R16, E5, E6) No Docker: silent candidates X (provider `None`) and Y (raises unavailable) → both failed with one `call.failed` each (`reason: missed_webhook_timeout`); return 2; `polls_total{fake, unknown}` +1, `{fake, unavailable}` +1 · `tests/test_dispatch_reconciliation.py`
- **TP18** (R10, R11, E7) No Docker: silent candidate Z and missing-report candidate M, both without provider id → Z failed (`call.failed`), M marked (`call.report.missing`), `polls_total` unchanged for every label, return 2 · `tests/test_dispatch_reconciliation.py`
- **TP19** (R13, R14, E8) No Docker: `PROVIDER_POLLS_PER_RUN` monkeypatched to 2, three silent candidates with provider `None` → 2 failed, the third unchanged with no event, `polls_total{fake, unknown}` +2, `{fake, deferred}` +1, return 2 · `tests/test_dispatch_reconciliation.py`
- **TP20** (R13, E8) No Docker: `PROVIDER_POLL_BUDGET_SECONDS` monkeypatched to 0, three silent candidates with provider ids → none failed, no event, `{fake, deferred}` +3, return 0 · `tests/test_dispatch_reconciliation.py`
- **TP21** (R13) No Docker: `PROVIDER_POLLS_PER_RUN` monkeypatched to 2, three silent candidates and one missing-report candidate, all provider `None` → the missing-report candidate is marked (alternation reserves it a slot), one silent candidate failed, two deferred · `tests/test_dispatch_reconciliation.py`
- **TP22** (R7, E11) No Docker: missing-report candidate whose provider answers `in-progress` → not marked, no `call.report.missing`, fresh `updated_at`, return 0 · `tests/test_dispatch_reconciliation.py`
- **TP23** (R12, E9) No Docker: provider `None` but the fake `fail_calls_missing_webhooks` answers `[]` for the call (locked / moved) → no `call.failed`, return 0; provider `ended` but the fake `insert_provider_ended_marker` answers False → no `call.ended` · `tests/test_dispatch_reconciliation.py`
- **TP24** (R19, E15) No Docker: two silent candidates with provider `None`; the fake fail function raises `asyncpg.PostgresError` for the second → `reconcile_calls` raises; the first call is `failed` and its `call.failed` is in the committed outbox; the second is unchanged · `tests/test_dispatch_reconciliation.py`
- **TP25** (R15, R17, E13) No Docker: `provider_status_poll_enabled=False`, fake repository (T05 style) returning one failed call and one missing report → `polls_total` unchanged for every label, one transaction opened, one `call.failed` and one `call.report.missing`, return 2; `Settings(_env_file=None).provider_status_poll_enabled is True` with the env var removed and False with `PROVIDER_STATUS_POLL_ENABLED=false` · `tests/test_dispatch_reconciliation.py`
- **TP26** (R6, R8, R14, E2, E14) Postgres: acme `ringing` call (provider id `t10-…`, 11 min, no markers), provider answers `ended` with `ended_reason` `customer-ended-call` and `ended_at` `2026-11-30T12:05:00+02:00` → every poll saw `open_transactions == 0`; the call is still `ringing`; one `call-event:<id>:call.ended` marker for acme; one `call.ended` outbox row for the call with payload `{provider_call_id, ended_reason: "customer-ended-call", ended_at: "2026-11-30T10:05:00+00:00"}`, `source_service` = settings.service_name, `correlation_id` = call id; no `call.failed` for it; `repairs_total{reconcile_calls, provider_ended}` +1 · `tests/test_dispatch_reconciliation.py`
- **TP27** (R9, E3) Postgres: as TP26 but `on_poll` inserts the API's marker for the call during the poll → no `call.ended` from the dispatcher, call not failed, still one marker; a second `reconcile_calls` → still no `call.ended`, call not failed · `tests/test_dispatch_reconciliation.py`
- **TP28** (R7, E1) Postgres: acme `in_progress` call 61 min old, provider `in-progress` → status still `in_progress`, `updated_at` within 5 s of `now()`, no `call.failed` outbox row for it · `tests/test_dispatch_reconciliation.py`
- **TP29** (R10, R12, E4) Postgres: acme `ringing` call 11 min old, provider `None`, `on_poll` moves it to `ended` → not failed, no `call.failed`; a second acme call with provider `None` and no staging → `failed`, `ended_reason` `missed_webhook_timeout`, one `call.failed` `{reason, call_job_id, provider_call_id}` · `tests/test_dispatch_reconciliation.py`
- **TP30** (R7, R11, R12) Postgres: acme `ended` calls 11 min old without report: P (provider `in-progress`) → `report_missing_at` NULL, no event; Q (provider `ended`) → marked, one `call.report.missing` with T05's payload; R (provider `None`, `on_poll` inserts a `call_reports` row) → not marked, no event · `tests/test_dispatch_reconciliation.py`

- **TP31** (R8, R9) Real row lock on a live call: marker insert on another connection returns False promptly, saves no marker; after unlock succeeds · `tests/test_call_repository.py`
- **TP32** (R8, R19) Outbox failure after ended marker insertion rolls back marker and event; retry emits once · `tests/test_dispatch_reconciliation.py`
- **TP33** (R7, R12) Active result followed by status change during poll leaves status/update time and events untouched · `tests/test_dispatch_reconciliation.py`
- **TP34** (R13, R14) Positive monotonic budget reaches exactly 20 s after first poll: later provider ids deferred, no-id candidates still acted on · `tests/test_dispatch_reconciliation.py`
- **TP35** (R13) Silent and report candidate SELECTs with limit 2 return oldest eligible rows first without writes · `tests/test_call_repository.py`
- **TP36** (R8) Missing provider end time yields a UTC poll-time event and matching marker timestamp · `tests/test_dispatch_reconciliation.py`
- **TP37** (R1, R3) Simulator transport stalls 6 s: total deadline raises unavailable in about 5 s · `tests/test_simulator_voice_provider.py`

## Out of scope
- Emitting `call.started` from the poll when the provider knows `startedAt` but our row never got `call.started` — Q3.
- Using the provider poll in `reconcile_dials` (already uses `find_call_by_idempotency_key`).
- Tracking ended reason / end / answer time in the simulator session (`call_session.py`, `webhook_client.py`, not owned) — Q2.
- `services/call_dispatcher/README.md`, `routes.py`, `metrics.py`, `repository.py` (not owned) — route shape unchanged.
- Recovery of stuck claimed jobs (`recover_stuck_jobs`) — T16.
- `ARCHITECTURE_REVIEW.md` F19 row, README §7, demo — T17.

## Open questions
- **Q1** The `DispatchRepository` facade (`repository.py`) is not owned by T10 in wave 2 — default: the reconciler calls the
  new `call_repository` module functions directly; the facade's existing methods keep their signatures — blocks: nothing.
- **Q2** The simulator records neither ended reason, end time nor answer time; `startedAt` is the session's creation time
  (`call_session.py:46`), so a no-answer call reports a non-null `startedAt` — default: `endedReason` / `endedAt` `null`;
  the dispatcher ignores `startedAt` and uses the poll time as `ended_at` — blocks: nothing.
- **Q3** A provider-ended call whose `call.started` was also lost has `started_at` NULL, so T05 finalizes it as `failed`
  with duration 0 (unbilled) — default: T10 emits only `call.ended`; emitting `call.started` too is a follow-up (and must not
  use the simulator's creation-time `startedAt`); T17 lists it — blocks: nothing.
- **Q4** Poll slots under load — default: alternating lists plus the R7 touch bound the delay to one timeout window per
  live call; `deferred` is counted for monitoring — blocks: nothing.
- **Q5** `call_dispatcher/metrics.py` is not owned and no new file outside `voice_providers/` is listed for T10 — default:
  the poll helper and counter live in `voice_providers/status_poll.py`; it may move to `call_dispatcher/` later — blocks: R14.
- **Q6** The new rows go into T05's test files, and spec 05's TP13-TP15 must set `provider_status_poll_enabled=False` —
  default: yes, the wave-2 owner of `call_repository.py` / `reconciliation.py` owns their test files — blocks: R15.
- **Q7** A provider that reports a call active forever keeps it open (touched every window) — default: accept for Vapi
  (calls end at the assistant's max duration); for the simulator a crashed scenario leaves the session `in-progress` until
  the simulator restarts (after which the poll answers 404 → failed) — T17 notes it — blocks: nothing.
- **Q8** Content of the dispatcher's marker `raw_payload` (NOT NULL) — default:
  `{"source": "provider_status_poll", "provider_call_id", "status": "ended", "ended_reason", "ended_at"}` — blocks: nothing.
- **Q9** Touching `calls.updated_at` for provider-active calls is a dispatcher write to `calls` beyond today's
  `ringing` / `failed` — default: allowed (status untouched; same effect as the API's `ringing` write); CONTRACTS section
  states it — blocks: R7.

## Verification
The exact commands, from `.claude/CLAUDE.md` § Verify, that prove this spec is done.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-10
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_voice_provider_base.py tests/test_provider_status_poll.py tests/test_voice_simulator_routes.py tests/test_simulator_voice_provider.py tests/test_vapi_voice_provider.py tests/test_call_repository.py tests/test_dispatch_reconciliation.py tests/test_reconcile_calls_query.py tests/test_simulator_idempotency.py tests/test_dispatch_flow.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
BASE=$(git -C /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-10 merge-base HEAD "$(grep '^- BASE:' /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/docs/features/001-architecture-revamp/decisions.md | tail -1 | sed 's/^- BASE: \([^ ]*\).*/\1/')")
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-10 "$BASE"
# After merge, from the main checkout only (dispatcher + simulator runtime changed):
docker compose up -d --build call-dispatcher voice-simulator scheduler && docker compose ps
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
