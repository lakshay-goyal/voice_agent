# Spec 11 — Post-call event split

Feature: 001-architecture-revamp · Task: T11 · Tier: deep · P: P7, P9 · Depends: T04, T06

## Problem
`PostCallProcessor.process` (`services/post_call_processor/processor.py:93-149`) runs the whole after-call workflow in
one consumer transaction with the call row locked (`repository.py:14-52`, `FOR UPDATE OF calls`): the storage upload,
the recording download (`artifacts/archiver.py:85-160`) and the CRM HTTP write (`processor.py:211-240`) all happen
while the lock is held, and a CRM outage retries and dead-letters the whole workflow (G9, S7). The CRM write uses its
own `CrmUpdater` (`crm/base.py:29-38`) instead of the shared `CrmProvider` (G7). When this task is done the
`call.finalized` handler only does database work and emits `post_call.artifacts_requested` and
`post_call.analysis_requested`; artifacts, analysis and the CRM update each run in their own handler with I/O in
`prepare` (T04) and a short transaction in `handle_prepared`; the CRM write goes through `shared/crm` and is marked
done in `calls.crm_synced_at` (migration 020).

## Requirements
- **R1** (P9) When `call.finalized` arrives for a call of the event's tenant whose `post_processed_at` is NULL, the
  post-call processor shall, inside the consumer transaction and without network I/O, lock the call row and save to the
  outbox `post_call.analysis_requested` and — only when the call has a non-empty transcript, at least one
  `call_messages` row or a recording URL — `post_call.artifacts_requested` (payloads in Contracts), and write nothing else.
- **R2** (P9) If `call.finalized` arrives for a call whose `post_processed_at` is set, then the post-call processor
  shall save no event and change no row.
- **R3** (P9) If `call.finalized`, `post_call.artifacts_requested`, `post_call.analysis_requested` or
  `post_call.crm_update_requested` names a call that does not exist for the event's tenant (unknown call or another
  tenant's call), then the post-call processor shall raise `ValueError` (retry, then dead letter, as today) without
  calling storage, the analyzer or the CRM, and without writing any row or event.
- **R4** (P9) When `post_call.artifacts_requested` arrives, the post-call processor shall in `prepare` (no transaction,
  no lock) read the call and its conversation lines, upload the transcript document when the call has lines or a
  transcript and no `transcript` artifact row yet, and download and upload the recording when the call has a recording
  URL and no `recording` artifact row yet; and in `handle_prepared` insert one `call_artifacts` row per uploaded object
  and save `artifact.stored` only for rows that were newly inserted.
- **R5** (P9) If the storage upload or the recording download fails in the artifacts `prepare`, then the post-call
  processor shall log it, count it in `post_call_artifacts_total` / `post_call_recording_downloads_total` as today, still
  handle the other artifact, and complete the event (no retry, no row for the failed artifact).
- **R6** (P9) When `post_call.analysis_requested` arrives for a call whose `post_processed_at` is NULL, the post-call
  processor shall in `prepare` read the call facts with its own short reads (no transaction, no lock) and call
  `CallAnalyzer.analyze` on the analyzer built by `create_call_analyzer(settings)` (or the injected one).
- **R7** (P9) When the analysis `handle_prepared` runs, the locked call's `post_processed_at` is still NULL and
  `prepared.analysis` is not None, the post-call processor shall, in that one transaction, re-read `list_tool_uses` on
  the transaction connection, rebuild `FinishedCall` with `build_finished_call(locked_row, event.payload)`, book the callback (rules unchanged), save intent, resolution
  status, summary (`COALESCE(NULLIF(summary, ''), generated)` as today) and `post_processed_at`, save the planned
  `notification.requested` events (rules unchanged), save `post_call.crm_update_requested` when the CRM applies (R9), and
  save `call.post_processed` with `crm_update_requested` instead of `crm_updated`.
- **R8** (P9) If the analysis `prepare` reads a call whose `post_processed_at` is set, then it shall not call the
  analyzer; and if the analysis `handle_prepared` finds `post_processed_at` set under the lock, then the post-call
  processor shall write nothing and save no event (no second callback, notification, CRM request or
  `call.post_processed`); the same holds when `prepared.analysis` is None (logged as a skip).
- **R20** (P9) If `CallAnalyzer.analyze` raises in the analysis `prepare`, then the post-call processor shall let it
  propagate (retry, then dead letter, T04 R5): no row or event is written and `post_processed_at` stays NULL.
- **R9** (P7) The analysis handler shall treat the CRM as applicable only when the call has a `customer_id`, a phone
  (`calls.customer_phone`, else the customer's `phone_number`) and the tenant has a commerce store in
  `tenant_integrations`; otherwise it shall count `post_call_crm_updates_total{result="skipped_no_customer"|"skipped_no_store"}`,
  save no `post_call.crm_update_requested` and set `crm_update_requested: false`.
- **R10** (P7) When `post_call.crm_update_requested` arrives for a call whose `crm_synced_at` is NULL and that still has
  a phone and a store, the post-call processor shall in `prepare` call
  `CrmProvider.record_call_outcome(UUID(tenant_id), store_id, CallOutcomeRecord(call_id, phone, intent,
  resolution_status, summary))` with intent, resolution status and summary from the payload, and in `handle_prepared`
  set `calls.crm_synced_at = now()` when the provider returned `True`.
- **R11** (P7) If `record_call_outcome` returns `False`, then the post-call processor shall leave `crm_synced_at` NULL,
  count `not_updated` and complete the event.
- **R12** (P7) If `record_call_outcome` raises `CrmUnavailableError`, then the CRM `prepare` shall let it propagate
  (retry with back-off, dead letter after the last delivery — mechanism proven by T04 TP11 — replayable); `crm_synced_at` stays NULL and the analysis
  results already committed stay unchanged.
- **R13** (P7) If the CRM `prepare` reads `crm_synced_at` set, or the call no longer has a `customer_id` or a phone, or
  the tenant no store,
  then it shall not call the CRM provider, write nothing and count `already_synced`, `skipped_no_customer` or
  `skipped_no_store`.
- **R14** (P7) The post-call processor shall reach the CRM only through `shared.crm.create_crm_provider(settings)` (or
  an injected `CrmProvider`); the package `services/post_call_processor/crm/` is removed.
- **R15** (P9) The `PostCallProcessorConsumer` shall be interested in `call.finalized`, `call.transfer_requested`,
  `post_call.artifacts_requested`, `post_call.analysis_requested` and `post_call.crm_update_requested`, and shall
  dispatch both `prepare` and `handle_prepared` through tables keyed by event type (`self.preparers`,
  `self.handlers`); an event type without a preparer gets `None` from `prepare` with no I/O.
- **R16** (P9) When the same event is delivered twice to the post-call processor, the second delivery shall be a
  `duplicate`: `prepare` does not run and no row, event, upload or CRM write happens again.
- **R17** (P9) If an event has no `tenant_id` or no `call_id`, then the post-call processor shall log a warning, return
  `None` from `prepare`, write nothing and complete the event (as today, `consumer.py:62-67`).
- **R18** (P9) When `call.transfer_requested` arrives, the post-call processor shall send the live heads-up exactly as
  today (`handoff.py:37-64`), with no `prepare` I/O.
- **R19** (P7) Migration `020_post_call_progress.sql` shall add `calls.crm_synced_at TIMESTAMPTZ NULL` with
  `IF NOT EXISTS`, and every new query shall filter by `tenant_id`.

## Decisions
- One `prepare` / `handle_prepared` pair per follow-up event, dispatched by tables on the consumer; `call.finalized` and
  `call.transfer_requested` have no preparer — source: contracts.md "Events", T04 interface, `.claude/rules/python-services.md` dispatch rule.
- Reads in `prepare` call the existing repository functions with `self.database` (pool shortcuts,
  `shared/database/connection.py:67-78`): no transaction, no lock; locking happens only in `handle_prepared` — source:
  T04 "prepare runs with NO open transaction and NO row lock".
- The artifacts handler reads the call from the database, not from the payload (a replay or a late report, T15, then
  archives what the database holds now). The CRM handler takes customer, phone and sync state from the database
  (`read_crm_target`) and the conclusions (intent, resolution status, summary) from the payload — exactly what
  `call.post_processed` reported, as today (`processor.py:134-136` sends `analysis.summary`, not the stored COALESCE
  summary); the payload's `customer_id` is informational — source: `call_context.py:55-81`, contracts.md payload.
- `post_call.artifacts_requested` is emitted only when there is something to archive (transcript, lines or recording
  URL); a no-answer call gets none — source: `processor.py:178` "A call without any conversation gets no transcript file".
- The transcript upload is skipped when a `transcript` artifact row exists (new; today it re-uploads and keeps the old
  row), so the stored object and its `size_bytes` row do not disagree outside a concurrent-request race (E21) — source:
  `repository.py:150-179` DO NOTHING keeps the first row.
- Storage and download failures keep today's semantics (log, metric, no retry) — source: `docs/CONTRACTS.md:277` A7
  "never block the rest"; changing it is Q2.
- The analysis `handle_prepared` rebuilds `FinishedCall` from the locked row (customer, consent, job) and uses only the
  `CallAnalysis` from `prepare`, so callback and notification rules see current data — source: `processor.py:108`.
- The CRM store check runs twice: in the analysis handler (do not emit a pointless request) and in the CRM `prepare`
  (the store may have been removed meanwhile) — source: `processor.py:221-228`.
- `crm_synced_at` is set only on `True`; `False` (unknown contact, rejected record) leaves it NULL because nothing was
  synced, and the event still completes (no retry, `crm/mock_http_updater.py:10-17`) — source: contracts.md row 020 "CRM handler's done marker".
- Unknown or wrong-tenant call on any follow-up keeps today's `ValueError` (retry, dead letter): follow-ups are emitted
  by this service after it found the row, so a missing row is a data problem that must stay visible — source:
  `processor.py:96-98`.
- `services/post_call_processor/crm/` is deleted (no shim); `tests/test_post_call_crm.py` is deleted with it because
  `tests/test_crm_provider.py` (T06) covers the same factory, in-memory, disabled and HTTP-mapping cases on the new
  package — source: T06 Out of scope "deleting the old package — T11"; `.claude/rules/tests.md` (no test deleted to make
  a check pass: the module under test is gone).
- `tenant_id` is converted with `UUID(str(event.tenant_id))` at the CRM call site — source: decisions.md T06 OPEN default (UUID).
- Counting fakes (`CountingAnalyzer`, `CountingCrmProvider`) are used only where "the analyzer / CRM was not called" is
  the requirement itself (cost or a second external write has no other observable trace: the in-memory CRM replaces a
  record on resend); everything else is asserted on rows, outbox, storage files (`st_mtime_ns`) and metrics — accepted
  exception to `.claude/rules/tests.md`, recorded in decisions.md.
- `call.post_processed` keeps its other keys; its only reader (`services/event_telemetry/consumer.py:107-109`) reads
  `resolution_status` — source: grep of `crm_updated`.
- `docs/CONTRACTS.md` is append-only this wave: T11 appends replacing blocks; T17 removes superseded lines
  (`:96`, `:125`, `:154`, `:271-272`, `:280`) — source: decisions.md.

## Contracts
Migration `db/migrations/020_post_call_progress.sql` (new; writer `services/post_call_processor/repository.py::mark_crm_synced`,
reader `read_crm_target`):
```sql
-- 020: post-call progress (001-architecture-revamp T11)
--   crm_synced_at: set by the post-call CRM handler once CrmProvider.record_call_outcome returned True.
--   NULL = not synced yet (pending, not applicable, or the CRM did not know the contact).
ALTER TABLE calls ADD COLUMN IF NOT EXISTS crm_synced_at TIMESTAMPTZ;
```
Event constants (`shared/events/event_types.py`, appended block "post-call follow-ups (001 T11)"):
```python
POST_CALL_ARTIFACTS_REQUESTED = "post_call.artifacts_requested"
POST_CALL_ANALYSIS_REQUESTED = "post_call.analysis_requested"
POST_CALL_CRM_UPDATE_REQUESTED = "post_call.crm_update_requested"
```
Events (producer and consumer: post-call-processor; all via `event.create_follow_up(type, payload, settings.service_name)`,
so `tenant_id`, `call_id`, `correlation_id` are copied and `causation_id` = the triggering event id):
```python
# post_call.artifacts_requested   (from call.finalized; T15 also emits it from call.report.enriched)
{"recording_url": str | None,          # locked row COALESCE(calls.recording_url, call_reports.recording_url)
 "has_transcript": bool}               # non-empty transcript (truthiness, as processor.py:178) or >= 1 call_messages row
# post_call.analysis_requested    (from call.finalized)
{"outcome": "completed" | "failed" | "transferred",   # build_finished_call(row, finalized payload).outcome
 "ended_reason": str | None,
 "provider_summary": str | None}       # locked row summary, None when blank
# post_call.crm_update_requested  (from the analysis handler)
{"customer_id": "<uuid>", "intent": str, "resolution_status": str, "summary": str}
# call.post_processed             (from the analysis handler; replaces the payload in docs/CONTRACTS.md:96)
{"intent": str, "resolution_status": str, "summary": str, "crm_update_requested": bool,
 "notification_requested": bool, "callback_call_job_id": str | None}
```
Pure builders (`services/post_call_processor/follow_ups.py`, new; callers `finalized.py`, `processor.py`, and T15's `late_report.py`):
```python
def build_artifacts_requested_payload(recording_url: str | None, has_transcript: bool) -> dict
def needs_artifacts(recording_url: str | None, has_transcript: bool) -> bool        # bool(recording_url) or has_transcript
def build_analysis_requested_payload(outcome: str, ended_reason: str | None, provider_summary: str | None) -> dict
    # provider_summary: None when None or blank after strip
def build_crm_update_requested_payload(customer_id, intent: str, resolution_status: str, summary: str) -> dict
    # customer_id -> str(customer_id)
def build_post_processed_payload(intent, resolution_status, summary, crm_update_requested: bool,
                                 notification_requested: bool, callback_call_job_id: str | None) -> dict
```
Repository (`services/post_call_processor/repository.py`; every function takes a `Connection` or the `Database`,
`tenant_id` first after it and in every WHERE):
```python
async def read_finished_call(connection_or_database, tenant_id: str, call_id: str) -> Record | None
    # same columns and joins as lock_finished_call (repository.py:27-52), WITHOUT "FOR UPDATE OF calls"
async def call_has_messages(connection_or_database, tenant_id: str, call_id: str) -> bool
    # SELECT EXISTS (SELECT 1 FROM call_messages WHERE tenant_id = $1 AND call_id = $2)
async def read_crm_target(connection_or_database, tenant_id: str, call_id: str) -> Record | None
    # SELECT calls.id, calls.customer_id, COALESCE(calls.customer_phone, customers.phone_number) AS customer_phone,
    #        calls.crm_synced_at
    # FROM calls LEFT JOIN customers ON customers.id = calls.customer_id AND customers.tenant_id = calls.tenant_id
    # WHERE calls.tenant_id = $1 AND calls.id = $2
async def mark_crm_synced(connection, tenant_id: str, call_id: str) -> bool
    # UPDATE calls SET crm_synced_at = now(), updated_at = now()
    # WHERE tenant_id = $1 AND id = $2 AND crm_synced_at IS NULL   -> True when one row changed
```
Archiver split (`services/post_call_processor/artifacts/archiver.py`; `archive_transcript` / `archive_recording` are removed):
```python
class CallArtifactArchiver:
    def __init__(self, storage: StorageProvider, source_service: str, recording_downloader: RecordingDownloader | None = None)
    async def upload_transcript(self, tenant_id: str, call_id: str, transcript: str | None, summary: str | None,
                                ended_reason: str | None, messages: list[dict]) -> StoredObject | None
        # put_object at transcript_storage_key; any storage error -> metric storage_error + log, returns None
    async def upload_recording(self, tenant_id: str, call_id: str, recording_url: str | None) -> StoredObject | None
        # None when no URL / no downloader; RecordingDownloadError or storage error -> metric + log, returns None
    async def record_artifact(self, event: DomainEvent, connection, kind: str, stored_object: StoredObject) -> bool
        # insert_call_artifact; True = new row + artifact.stored saved; False = row existed (metric already_stored)
```
Steps (one module each; each `prepare` returns a frozen dataclass, never `None`; `handle_prepared` raises `TypeError`
when given anything else):
```python
# services/post_call_processor/finalized.py (new)
async def handle_call_finalized(event, connection, prepared, source_service: str) -> None        # R1-R3, no preparer

# services/post_call_processor/artifacts/archive_step.py (new)
@dataclass(frozen=True)
class PreparedArtifacts:
    stored: tuple[tuple[str, StoredObject], ...]          # (kind, object) uploaded in prepare, transcript first
class ArtifactArchiveStep:
    def __init__(self, database: Database, archiver: CallArtifactArchiver)
    async def prepare(self, event) -> PreparedArtifacts
    async def handle_prepared(self, event, connection, prepared: PreparedArtifacts) -> None

# services/post_call_processor/processor.py (analysis step; store_artifacts / update_crm / process removed)
@dataclass(frozen=True)
class PreparedAnalysis:
    analysis: CallAnalysis | None                          # None = already post-processed when read in prepare
class PostCallProcessor:
    def __init__(self, database: Database, settings: Settings, analyzer: CallAnalyzer)
    async def prepare(self, event) -> PreparedAnalysis
    async def handle_prepared(self, event, connection, prepared: PreparedAnalysis) -> None

# services/post_call_processor/crm_update.py (new)
CRM_RESULTS = ("updated", "not_updated", "skipped_no_customer", "skipped_no_store", "already_synced")
@dataclass(frozen=True)
class PreparedCrmUpdate:
    result: str                                            # one of CRM_RESULTS
class CrmUpdateStep:
    def __init__(self, database: Database, crm_provider: CrmProvider)
    async def prepare(self, event) -> PreparedCrmUpdate    # CrmUnavailableError propagates
    async def handle_prepared(self, event, connection, prepared: PreparedCrmUpdate) -> None
```
Consumer (`services/post_call_processor/consumer.py`; T15 adds one `handlers` entry and one interested type, T14 changes nothing here):
```python
Handler = Callable[[DomainEvent, asyncpg.Connection, Any], Awaitable[None]]
class PostCallProcessorConsumer(BaseEventConsumer):
    consumer_name = "post-call-processor"
    interested_event_types = {CALL_FINALIZED, CALL_TRANSFER_REQUESTED, POST_CALL_ARTIFACTS_REQUESTED,
                              POST_CALL_ANALYSIS_REQUESTED, POST_CALL_CRM_UPDATE_REQUESTED}
    def __init__(self, database, event_bus, settings, storage: StorageProvider | None = None,
                 analyzer: CallAnalyzer | None = None, crm_provider: CrmProvider | None = None,
                 recording_downloader: RecordingDownloader | None = None)
        # defaults: create_storage_provider, create_call_analyzer, create_crm_provider, RecordingDownloader(settings)
    self.artifact_step: ArtifactArchiveStep
    self.analysis_step: PostCallProcessor
    self.crm_step: CrmUpdateStep                                           # .crm_provider is the provider in use
    self.preparers: dict[str, Callable[[DomainEvent], Awaitable[Any]]]   # artifacts / analysis / crm step .prepare
    self.handlers: dict[str, Handler]
        # CALL_FINALIZED -> self._handle_finalized, CALL_TRANSFER_REQUESTED -> self._handle_transfer,
        # the three follow-ups -> <step>.handle_prepared
    async def _handle_finalized(self, event, connection, prepared) -> None   # handle_call_finalized(..., settings.service_name)
    async def _handle_transfer(self, event, connection, prepared) -> None    # send_handoff_heads_up(event, connection, settings)
    async def prepare(self, event) -> Any            # missing ids -> None; no preparer -> None
    async def handle_prepared(self, event, connection, prepared) -> None   # missing ids -> warning, return
    async def handle_event(self, event, connection) -> None                # = handle_prepared(event, connection, None)
```
Metrics (`services/post_call_processor/metrics.py`): `post_call_crm_updates_total{result}` help text lists the five
`CRM_RESULTS` (the old `disabled` label is dropped: the disabled provider returns `False` → `not_updated`); no new metric.

`docs/CONTRACTS.md` appended (T11 block): migration row `| 020_post_call_progress.sql | post-call-processor (001 T11) |
calls.crm_synced_at (CRM handler done marker) |`; three domain-event rows and a replacing `call.post_processed` row
(payloads above); a "Who consumes what" row `| post-call-processor (001 T11, replaces the row above) | call.finalized
(emits post_call.artifacts_requested, post_call.analysis_requested), post_call.artifacts_requested (artifact.stored),
post_call.analysis_requested (call.post_processed, notification.requested, call_job.scheduled,
post_call.crm_update_requested), post_call.crm_update_requested (none), call.transfer_requested (unchanged) |`; a
"Shared interfaces" note that the CRM updater row is replaced by T06's `CrmProvider`; section "Post-call processing
after the event split (001-architecture-revamp T11)" with the handler table below, stating that it replaces the
"ONE transaction with the call row lock" sentence (`:271-272`) and the A10 row (`:280`).

| Event | `prepare` (no transaction) | `handle_prepared` (one short transaction) | Done marker |
|---|---|---|---|
| `call.finalized` | — | lock call; skip if `post_processed_at`; emit artifacts (if needed) + analysis requests | `processed_events` |
| `post_call.artifacts_requested` | read call; upload transcript / download + upload recording when no row yet | insert rows; `artifact.stored` for new rows | `call_artifacts` UNIQUE `(call_id, kind)` |
| `post_call.analysis_requested` | read facts; skip if processed; `CallAnalyzer.analyze` | lock call; skip if processed; callback, conclusions, notifications, CRM request, `call.post_processed` | `calls.post_processed_at` |
| `post_call.crm_update_requested` | read phone, store, `crm_synced_at`; `CrmProvider.record_call_outcome` | `crm_synced_at = now()` when `True` | `calls.crm_synced_at` + `Idempotency-Key: crm:<call_id>` |

## Changes
1. `docs/CONTRACTS.md` — append the T11 block described in Contracts (no in-place edits).
2. `db/migrations/020_post_call_progress.sql` (new) — as in Contracts, modelled on `db/migrations/015_post_call_processing.sql`.
3. `shared/events/event_types.py` — append the commented block with the three constants.
4. `services/post_call_processor/follow_ups.py` (new) — pure payload builders per Contracts.
5. `services/post_call_processor/repository.py` — add `read_finished_call`, `call_has_messages`, `read_crm_target`,
   `mark_crm_synced`; module docstring says which functions run on the pool (prepare) and which in the transaction.
6. `services/post_call_processor/artifacts/archiver.py` — split into `upload_transcript`, `upload_recording`,
   `record_artifact` per Contracts; docstring "runs inside the call.finalized transaction" replaced.
7. `services/post_call_processor/artifacts/archive_step.py` (new) — `PreparedArtifacts`, `ArtifactArchiveStep`
   (`prepare` reads `read_finished_call`, `list_call_messages`, `call_artifact_exists` on `self.database`).
8. `services/post_call_processor/finalized.py` (new) — `handle_call_finalized` (lock, skip, `call_has_messages`, two follow-ups).
9. `services/post_call_processor/processor.py` — becomes the analysis step per Contracts: `prepare` (short reads +
   analyzer), `handle_prepared` (lock, skip, callback, conclusions, notifications, CRM request via
   `find_store_id_for_tenant(connection, UUID(tenant_id))`, `call.post_processed`); `store_artifacts`, `update_crm` and
   `process` removed; module docstring rewritten (step ids A8, A9, A11, A14).
10. `services/post_call_processor/crm_update.py` (new) — `CrmUpdateStep` per Contracts; `prepare` uses
    `read_crm_target` and `find_store_id_for_tenant(self.database, UUID(tenant_id))`; metric in `handle_prepared`.
11. `services/post_call_processor/metrics.py` — `POST_CALL_CRM_UPDATES` help text lists `CRM_RESULTS`.
12. `services/post_call_processor/consumer.py` — five interested types, `self.preparers` / `self.handlers` tables,
    `prepare` / `handle_prepared` / `handle_event` per Contracts; transfer path calls `send_handoff_heads_up` unchanged.
13. `services/post_call_processor/crm/` — delete the package (`__init__.py`, `base.py`, `factory.py`,
    `in_memory_updater.py`, `mock_http_updater.py`, `disabled_updater.py`).
14. `services/post_call_processor/__init__.py`, `services/post_call_processor/README.md` — describe the four handlers and
    the follow-up events; drop the `crm/` row.
15. `tests/test_post_call_crm.py` — delete (module deleted; cases covered by `tests/test_crm_provider.py`, T06).
16. `tests/test_post_call_follow_ups.py` (new) — TP01-TP02, pure, no Docker.
17. `tests/test_post_call_archiver.py` (new) — TP03-TP05, `LocalStorageProvider(tmp_path)`, small `FakeStorage` /
    `FakeRecordingDownloader` / `FakeConnection`, no Docker.
18. `tests/test_post_call_processor.py` — rewritten for the analysis step (TP06-TP12): `FakeConnection` as today
    (`tests/test_post_call_processor.py:28-77`; its `tenant_integrations` `fetchval` answers the store, and tests read
    `post_call.crm_update_requested` from its outbox list), `prepare` against a `FakeDatabase` answering the
    same reads; no Docker.
19. `tests/test_post_call_repository.py` (new) — TP13-TP15, Postgres.
20. `tests/test_post_call_consumer.py` (new) — TP16-TP37, Postgres, through `PostCallProcessorConsumer._handle_once`.

Postgres tests skip when Postgres is unreachable and commit nothing (pattern of specs 01/05): `Database(get_settings().database_url)`,
one connection from `database.pool.acquire()`, an outer transaction rolled back at the end, and a `SavepointDatabase`
in the test (`transaction()` = nested `connection.transaction()`; `fetch` / `fetchrow` / `fetchval` / `execute` delegate)
passed as the consumer's `database`. Each test inserts two throwaway tenants (unique `slug`), a customer, a call
(`status='finalized'`, `provider_call_id` `t11-<uuid>`) and, when needed, a `tenant_integrations` commerce row with store id
`t11-store-<uuid>`; outbox rows are read back with `SELECT envelope FROM outbox_events WHERE envelope->>'call_id' = $1`
and fed to `_handle_once` with `DomainEvent.from_dict`. Every test builds its own chain inside its own transaction
(helpers in the test file: `run_finalized(consumer, connection, call_id) -> list[dict]` returns the follow-up envelopes,
`run_analysis(...)` likewise); no row depends on another row's state. Fakes: `LocalStorageProvider(tmp_path)`,
`FakeRecordingDownloader` (returns a `DownloadedRecording` or raises `RecordingDownloadError`), `KeywordCallAnalyzer`
or `CountingAnalyzer` (wraps it, counts `analyze` calls), `InMemoryCrmProvider` with `add_contact` (T06) or
`CountingCrmProvider` (subclass counting `record_call_outcome` calls). The migration 020 column must exist
(`python -m shared.database.migrate` in Verification).

## Edge cases
- **E1** `call.finalized` for a no-answer call (no transcript, no lines, no recording) → only `post_call.analysis_requested` (R1).
- **E2** Second `call.finalized` with a new event id after the analysis finished → nothing emitted (R2).
- **E3** Second `call.finalized` with a new event id before the analysis finished → two analysis requests; the second
  one's `handle_prepared` finds `post_processed_at` set and writes nothing (R8).
- **E4** Two analysis deliveries race (both `prepare`d before either commits) → one set of conclusions, one callback,
  one `call.post_processed` (R8).
- **E5** Analysis `prepare` sees `post_processed_at` already set → analyzer not called (R8).
- **E6** Artifacts request delivered after both rows exist (late replay) → no upload, no download, no new row or event (R4).
- **E7** Recording host not allowed / download fails → transcript still stored, event completes, recording row absent (R5).
- **E8** Storage down for the transcript → recording still stored, event completes (R5).
- **E9** Artifacts request before or after the analysis → both complete independently (R4, R6).
- **E10** CRM down → CRM event retried and dead-lettered; `call.post_processed` and notifications already committed (R12).
- **E11** CRM recovered → redelivery records once, `crm_synced_at` set (R10).
- **E12** CRM does not know the customer (`False`) → `crm_synced_at` NULL, event completes (R11).
- **E13** Store removed between analysis and CRM handler → `skipped_no_store`, no CRM call (R13).
- **E14** CRM request for an already synced call (manual replay under a new id) → `already_synced`, no CRM call (R13).
- **E15** Call without customer or phone, or tenant without store → no CRM request, `crm_update_requested: false` (R9).
- **E16** Another tenant's event names this call (any of the four handlers) → `ValueError`, nothing written, no I/O (R3).
- **E17** Same event delivered twice (each of the five types) → second is `duplicate` (R16).
- **E18** Event without `tenant_id` / `call_id` → warning, nothing written, acknowledged (R17).
- **E19** `handle_prepared` raises after a CRM write (DB down) → retry runs `prepare` again; the PUT is idempotent by
  `crm:<call_id>`; `crm_synced_at` set once (R10, R16).
- **E20** Live transfer during the call → heads-up unchanged (R18).
- **E21** Two concurrent artifacts requests both pass the row check and both upload; the second insert hits DO NOTHING
  (`already_stored`); the object may hold the later upload while the row keeps the first size — accepted (R4).
- **E22** Analyzer raises (bug, unexpected error) → analysis event retried / dead-lettered, call stays unprocessed (R20).

## Test plan
TDD order: contracts and pure logic first, then service, then entry point. One row = one test.
- **TP01** (R1, R7) `build_artifacts_requested_payload("http://x/r.wav", True)` → `{"recording_url": "http://x/r.wav", "has_transcript": True}`; `needs_artifacts(None, False)` → False, `needs_artifacts(None, True)` / `needs_artifacts("u", False)` → True; `build_analysis_requested_payload("completed", None, "  ")` → `provider_summary` None; `build_post_processed_payload(...)` has key `crm_update_requested` and no `crm_updated` · `tests/test_post_call_follow_ups.py`
- **TP02** (R9) `build_crm_update_requested_payload(UUID(...), "refund", "unresolved", "S")` → `customer_id` is the str UUID, other keys copied · `tests/test_post_call_follow_ups.py`
- **TP03** (R4) `upload_transcript` with `LocalStorageProvider(tmp_path)` → file at `tenants/<t>/calls/<id>/transcript.json`, returned `StoredObject` with that key; `record_artifact` on a `FakeConnection` whose insert returns an id → returns True and one `artifact.stored` envelope; insert returning None → False, no envelope · `tests/test_post_call_archiver.py`
- **TP04** (R5, E8) `FakeStorage` whose `put_object` raises `OSError` → `upload_transcript` returns None, `post_call_artifacts_total{transcript,storage_error}` +1 · `tests/test_post_call_archiver.py`
- **TP05** (R5, E7) `FakeRecordingDownloader` raising `RecordingDownloadError("url_not_allowed", ...)` → `upload_recording` returns None, `post_call_recording_downloads_total{url_not_allowed}` +1; no URL → None with no download attempt counted; download OK but `put_object` raises → None, `post_call_artifacts_total{recording,storage_error}` +1 · `tests/test_post_call_archiver.py`
- **TP06** (R6, R7) Regression of today's first scenario on the analysis step: unresolved call with a customer and store → after `prepare` + `handle_prepared`: one `UPDATE calls` with `callback_scheduled`, one `call_job.scheduled`, one `post_call.crm_update_requested` `{customer_id, intent, resolution_status: "callback_scheduled", summary}`, a customer-summary `notification.requested`, one `call.post_processed` with `crm_update_requested: True` · `tests/test_post_call_processor.py`
- **TP07** (R7) Regression: failed call → support alert, no callback, `call.post_processed.resolution_status == "failed"` · `tests/test_post_call_processor.py`
- **TP08** (R7) Regression: `schedule_callback` tool succeeded during the call → no `call_job.scheduled` · `tests/test_post_call_processor.py`
- **TP09** (R7) Regression: unanswered outbound call that will be redialed → no support alert; last redial → alert · `tests/test_post_call_processor.py`
- **TP10** (R8, E3) `handle_prepared` with a locked row whose `post_processed_at` is set → no `UPDATE calls`, no outbox event · `tests/test_post_call_processor.py`
- **TP11** (R8, E5) `prepare` with a `FakeDatabase` returning a row with `post_processed_at` set and a `CountingAnalyzer` → `PreparedAnalysis(analysis=None)`, analyzer count 0 · `tests/test_post_call_processor.py`
- **TP12** (R9, E15) Call without customer → no `post_call.crm_update_requested`, `crm_update_requested: False`, `post_call_crm_updates_total{skipped_no_customer}` +1; customer with `customer_phone` and `customer_phone_number` both None → same with `skipped_no_customer`; customer with phone but store lookup None → same with `skipped_no_store` · `tests/test_post_call_processor.py`
- **TP13** (R19) Postgres: `read_finished_call` returns the call for its tenant and None for the other tenant; in a fresh savepoint after `read_finished_call`, `SELECT mode FROM pg_locks WHERE pid = pg_backend_pid() AND relation = 'calls'::regclass AND mode = 'RowShareLock'` returns no row; positive control: in another fresh savepoint after `lock_finished_call` it returns one row · `tests/test_post_call_repository.py`
- **TP14** (R19) Postgres: `call_has_messages` True after inserting one `call_messages` row, False for the other tenant; `read_crm_target` returns `customer_phone` from the customer when `calls.customer_phone` is NULL, None for the other tenant · `tests/test_post_call_repository.py`
- **TP15** (R10, R19) Postgres: `mark_crm_synced` → True and `crm_synced_at` not NULL; second call → False and the timestamp unchanged; with the other tenant's id → False and the column stays NULL · `tests/test_post_call_repository.py`
- **TP16** (R1) Consumer: `call.finalized` (outcome `completed`) for a call with transcript and recording URL → `success`; outbox holds exactly `post_call.artifacts_requested {recording_url, has_transcript: true}` and `post_call.analysis_requested {outcome: "completed", ended_reason, provider_summary}`, both with the call's `tenant_id`, `call_id` and `causation_id` = the finalized event id; call row unchanged (`post_processed_at` NULL, `intent` NULL); same event again → `duplicate`, still exactly one artifacts and one analysis request · `tests/test_post_call_consumer.py`
- **TP17** (R1, E1) `call.finalized` for a call with no transcript, no lines, no recording → only `post_call.analysis_requested` · `tests/test_post_call_consumer.py`
- **TP18** (R2, E2) `call.finalized` (new event id) for a call with `post_processed_at` set → `success`, no outbox row · `tests/test_post_call_consumer.py`
- **TP19** (R3, E16) `call.finalized` whose `tenant_id` is tenant B and `call_id` is tenant A's call → `_handle_once` raises `ValueError`; no outbox row, no `processed_events` row · `tests/test_post_call_consumer.py`
- **TP20** (R4, R16) `post_call.artifacts_requested` (built by this test's own `call.finalized` run) with `FakeRecordingDownloader` returning a WAV → two `call_artifacts` rows (transcript, recording) for tenant A, two objects under `tmp_path`, two `artifact.stored`; same event again → `duplicate`, still two rows and two events, both files' `st_mtime_ns` unchanged, `post_call_recording_downloads_total{downloaded}` unchanged · `tests/test_post_call_consumer.py`
- **TP21** (R4, E6) A second artifacts request with a new event id after both rows exist → `success`, `post_call_recording_downloads_total{downloaded}` unchanged, both files' `st_mtime_ns` unchanged, no new row or event · `tests/test_post_call_consumer.py`
- **TP22** (R5, E7) Downloader raising `RecordingDownloadError` → `success`; transcript row and one `artifact.stored`; no recording row · `tests/test_post_call_consumer.py`
- **TP23** (R3, E16) Artifacts request from tenant B naming tenant A's call → `ValueError`; no file under `tmp_path`, no row · `tests/test_post_call_consumer.py`
- **TP24** (R6, R7, R16) `post_call.analysis_requested` (built by this test's own `call.finalized` run) for an unresolved call of a customer with a store → `success`; call row has `intent`, `resolution_status = callback_scheduled`, a summary, `post_processed_at`; outbox holds one `call_job.scheduled`, ≥ 1 `notification.requested`, one `post_call.crm_update_requested`, one `call.post_processed {crm_update_requested: true}`; same event again → `duplicate`, analyzer count still 1, no new outbox rows · `tests/test_post_call_consumer.py`
- **TP25** (R8, E4) Race: `consumer.prepare(e2)` for a second analysis request (new id), then `_handle_once(e1)`, then `handle_prepared(e2, conn, p2)` inside a savepoint → exactly one `call.post_processed`, one `call_job.scheduled`, one `post_call.crm_update_requested` for the call · `tests/test_post_call_consumer.py`
- **TP26** (R3, E16) Analysis request from tenant B naming tenant A's call → `ValueError`; analyzer count 0; tenant A's call unchanged · `tests/test_post_call_consumer.py`
- **TP27** (R10, R16) `post_call.crm_update_requested` (built by this test's own finalized → analysis chain) with `InMemoryCrmProvider` holding the contact for the store and phone → `success`; `records_by_store[store][call_id]` has the payload's intent, resolution status and summary; `crm_synced_at` set; same event again → `duplicate`, CRM write count 1 · `tests/test_post_call_consumer.py`
- **TP28** (R12, E10, E11) Provider with `unavailable = True` → `_handle_once` raises `CrmUnavailableError`; no `processed_events` row, `crm_synced_at` NULL, `post_processed_at` and `call.post_processed` from this test's analysis run still present; set `unavailable = False`, deliver again → `success`, one record, `crm_synced_at` set · `tests/test_post_call_consumer.py`
- **TP29** (R11, E12) No contact added (provider returns False) → `success`, `crm_synced_at` NULL, `post_call_crm_updates_total{not_updated}` +1 · `tests/test_post_call_consumer.py`
- **TP30** (R13, E13, E14) Store row deleted before the CRM request → `success`, CRM write count 0, `skipped_no_store` +1; call with `crm_synced_at` already set and a CRM request under a new id → CRM write count 0, `already_synced` +1, timestamp unchanged · `tests/test_post_call_consumer.py`
- **TP31** (R3, E16) CRM request from tenant B naming tenant A's call → `ValueError`; CRM write count 0; `crm_synced_at` NULL · `tests/test_post_call_consumer.py`
- **TP32** (R15, R18, E20) `PostCallProcessorConsumer.interested_event_types` equals the five types; `call.transfer_requested` through `_handle_once` → one `notification.requested` with template `human_handoff`; `await consumer.prepare(transfer_event)` returns None; same event again → `duplicate` · `tests/test_post_call_consumer.py`
- **TP33** (R17, E18) Parametrized over {missing `tenant_id`, missing `call_id`} × {`call.finalized`, `post_call.artifacts_requested`, `post_call.analysis_requested`, `post_call.crm_update_requested`}: `await consumer.prepare(event)` returns None; calling `handle_prepared(event, conn, None)` inside a savepoint writes no row and no outbox event; analyzer count 0, CRM write count 0 · `tests/test_post_call_consumer.py`
- **TP34** (R14) A consumer built with `Settings(crm_provider="memory")` and no injected provider has `consumer.crm_step.crm_provider` of type `shared.crm.InMemoryCrmProvider`; after `add_contact` on it the finalized → analysis → CRM chain records one outcome; `importlib.import_module("services.post_call_processor.crm.base")` raises `ModuleNotFoundError` and `services/post_call_processor/crm/__init__.py` does not exist (a leftover `__pycache__` folder cannot fake the module) · `tests/test_post_call_consumer.py`
- **TP35** (R20, E22) Consumer with an analyzer that raises `RuntimeError("boom")` → `_handle_once` of the analysis request raises; no `processed_events` row, `post_processed_at` NULL, no outbox row besides the test's own finalized follow-ups · `tests/test_post_call_consumer.py`
- **TP36** (R10, R16, E19) CRM chain where the first `mark_crm_synced` raises `OSError` (the test wraps `repository.mark_crm_synced` with `monkeypatch`, raising once) → first `_handle_once` raises, `crm_synced_at` NULL, no `processed_events` row; second delivery → `success`, `records_by_store[store]` holds exactly one record for the call, `crm_synced_at` set · `tests/test_post_call_consumer.py`
- **TP37** (R4, R6, E9) Analysis request handled before the artifacts request (both from this test's finalized run) → both `success`; two `call_artifacts` rows and one `call.post_processed` for the call · `tests/test_post_call_consumer.py`

- **TP38** (R7) Prepare unresolved analysis then change consent or add a succeeded callback tool before handle; no callback, conclusions still saved · `tests/test_post_call_processor.py`
- **TP39** (R4, R5) Transcript storage fails but recording succeeds → recording row/event/object only · `tests/test_post_call_consumer.py`
- **TP40** (R13) Remove customer or both phones after analysis → CRM skipped_no_customer, no sync/provider write · `tests/test_post_call_consumer.py`
- **TP41** (R1, R4) Messages-only call emits artifacts request and archives the message · `tests/test_post_call_consumer.py`
- **TP42** (R4) Stale artifacts payload says nothing available; current database transcript/recording still archived · `tests/test_post_call_consumer.py`

## Out of scope
- `LlmCallAnalyzer` and the `llm` factory branch — T14 (plugs into `create_call_analyzer`, no edit here).
- Reacting to `call.report.enriched` — T15 (adds one handler entry in `consumer.py` and `late_report.py`).
- Retrying artifact storage failures — Q2.
- `docs/ARCHITECTURE_REVIEW.md` G7 / G9 / S7 rows, `docs/CODEBASE_GUIDE.md:76` (`CrmUpdater` example), `services/README.md`
  — T17 / Q4.
- In-place removal of superseded `docs/CONTRACTS.md` lines — T17.

## Open questions
- **Q1** The finalized handler only emits; should it also mark the call (e.g. `post_call_requested_at`) so a second
  `call.finalized` with a new id emits nothing? — default: no new column (contracts.md fixes 020 to `crm_synced_at`);
  duplicates are absorbed by `post_processed_at` and the artifact UNIQUE key (E3) — blocks: nothing.
- **Q2** Now that artifacts have their own event, should a transient storage error raise (retry, dead letter) instead
  of being logged? — default: keep today's log-and-continue (CONTRACTS A7); a later change may raise only for storage
  errors, never for `RecordingDownloadError` — blocks: nothing.
- **Q3** `StorageProvider.put_object` implementations (`shared/storage/minio_provider.py`, `gcs_provider.py`) pass no
  explicit timeout, and T04 adds no deadline around `prepare` (T04 Q7) — default: accept for this task (storage is not
  owned); T17 records it as a known limitation — blocks: nothing.
- **Q4** Stale references to the old CRM package and flow are not owned by T11: `docs/CODEBASE_GUIDE.md:76`,
  `services/README.md`, `README.md:71` (`CrmUpdater`), `tests/README.md:17,22` and `services/commerce_mock/README.md:25`
  (link `tests/test_post_call_crm.py`), `.claude/skills/add-provider/SKILL.md:11` (example path) —
  default: T17 updates them — blocks: nothing.
- **Q5** contracts.md lists `call.finalized` as the only producer of `post_call.artifacts_requested` besides T15; T11 emits
  it only when there is something to archive — default: as specified (R1); contracts.md wording unchanged — blocks: nothing.

## Verification
The exact commands, from `.claude/CLAUDE.md` § Verify, that prove this spec is done.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-11
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m shared.database.migrate   # applies 020 (IF NOT EXISTS) to the local Postgres
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_post_call_follow_ups.py tests/test_post_call_archiver.py tests/test_post_call_processor.py tests/test_post_call_repository.py tests/test_post_call_consumer.py tests/test_post_call_handoff.py tests/test_post_call_artifacts.py tests/test_post_call_recordings.py tests/test_crm_provider.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-11 "$(git -C /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-11 merge-base HEAD feat/workflow-alignment)"   # base = BASE branch in decisions.md
# After merge, from the main checkout only (post-call runtime changed):
docker compose up -d --build migrate post-call-processor && docker compose ps
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
