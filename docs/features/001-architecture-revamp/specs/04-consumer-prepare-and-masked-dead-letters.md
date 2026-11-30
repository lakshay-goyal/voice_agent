# Spec 04 — Consumer prepare step and masked dead letters

Feature: 001-architecture-revamp · Task: T04 · Tier: deep · P: P9, P11 (enables P6) · Depends: —

## Problem
`BaseEventConsumer._handle_once` (`shared/events/base_consumer.py:244-284`) runs everything a handler does inside one
transaction, so a handler that calls a provider (e-mail, CRM, LLM) holds a database transaction and row locks across
network I/O (G6, G9, S7). Dead letters store the raw envelope (`base_consumer.py:299`,
`services/outbox_relay/repository.py:92`) and stream the raw text (`base_consumer.py:303-304`), so phone numbers,
e-mails and names sit unmasked in `dead_letter_events` (F14). When this task is done the base class offers `prepare()`
(I/O with no transaction, before the idempotency claim) and `handle_prepared()` (DB work with the prepared result,
inside the transaction); consumers that do not override `prepare` keep today's transaction, outcomes and retry timing;
and both dead-letter writers store a PII-masked envelope that still replays under its original ids.

## Requirements
- **R1** (P9) The `BaseEventConsumer` shall provide `async prepare(event) -> Any` returning `None` by default and
  `async handle_prepared(event, connection, prepared) -> None` that by default awaits `self.handle_event(event, connection)`;
  `handle_event` stays the abstract method with an unchanged signature.
- **R2** (P9) When a consumer that overrides `prepare` receives an interested event whose `(consumer_name, event_id)` row
  already exists in `processed_events`, the base consumer shall skip `prepare`, open no transaction, record outcome
  `duplicate` and acknowledge the message.
- **R3** (P9) When a consumer that overrides `prepare` receives an interested event with no `processed_events` row, the
  base consumer shall call `prepare(event)` while no transaction is open, then open one transaction, claim
  `processed_events`, and call `handle_prepared(event, connection, prepared)` with the exact object `prepare` returned;
  on commit it records outcome `success` and acknowledges.
- **R4** (P9) If the `processed_events` claim inside the transaction finds the row already present (another worker won
  after the pre-check), then the base consumer shall not call `handle_prepared`, discard the prepared result, record
  outcome `duplicate` and acknowledge.
- **R5** (P9) If `prepare` raises, then the base consumer shall handle it exactly like a `handle_event` failure today:
  no transaction is opened, no `processed_events` row is written, the error is remembered for the dead letter, outcome
  `retry`, the message is not acknowledged, and the reclaim step retries it and dead-letters it after
  `1 + consumer_max_retries` deliveries.
- **R6** (P9) If `handle_prepared` raises, then the base consumer shall roll the transaction back (no `processed_events`
  row) and leave the message pending, so the next delivery calls `prepare` again.
- **R7** (P9) If the `processed_events` pre-check read raises (database down, malformed id), then the base consumer
  shall not call `prepare`, open no transaction, remember the error, record outcome `retry` and leave the message
  unacknowledged.
- **R8** (P9) While a consumer does not override `prepare`, the base consumer shall run no query outside the transaction
  and keep today's processing: exactly one transaction per delivery with the claim and `handle_event`, the same
  outcomes, metrics, acknowledgements and retry / dead-letter timing; only the stored and streamed dead-letter content
  changes (R9-R14).
- **R9** (P11) When a consumer dead-letters a parsed event, the base consumer shall store in
  `dead_letter_events.envelope` the result of `mask_dead_letter_envelope(event.model_dump(mode="json"))`, and keep the
  `consumer_name`, `event_id`, `event_type`, `tenant_id` columns as today (raw; tenant NULL when unknown).
- **R10** (P11) The `mask_dead_letter_value(value)` function shall return what `mask_pii(value)` returns, except that every
  UUID substring (`UUID_PATTERN`) inside a string is left unchanged — a value under a secret-looking key is still `***`
  and a value under a PII-name key is still first letter + `***`; it never raises for any JSON value and never mutates
  its input.
- **R11** (P11) The `mask_dead_letter_envelope(envelope)` function shall return the header keys
  (`DEAD_LETTER_HEADER_FIELDS`) with their exact values merged with `mask_dead_letter_value` applied to the dict of all
  other keys (so a top-level secret or PII-name key is masked by its key rule).
- **R12** (P11) When a consumer dead-letters a message that could not be parsed, the base consumer shall store
  `{"raw": mask_dead_letter_value(raw_data)}` as the envelope.
- **R13** (P11) When the outbox relay quarantines a row, `insert_dead_letter` shall store
  `mask_dead_letter_envelope(envelope)` when the envelope is a dict and `mask_dead_letter_value(envelope)` otherwise,
  and keep `consumer_name`, `event_id`, `event_type`, `tenant_id` raw.
- **R14** (P11) When a consumer dead-letters a message, the base consumer shall compute the masked forms before the
  INSERT and send the dead-letter stream the masked copy (`json.dumps` of the masked envelope for a parsed event,
  `mask_dead_letter_value(raw_data)` for an unparseable one), also when the INSERT raises (default of Q2).
- **R15** (P11) If the dead-letter INSERT raises during the reclaim step, then the base consumer shall still publish the
  masked stream copy, record outcome `left_pending` and leave the message unacknowledged (as today).
- **R16** (P11) The masked envelope of a parsed event shall still parse with `DomainEvent.from_dict` and carry the
  original `event_id`, `event_type`, `tenant_id` and `call_id`, so `POST /api/dead-letters/{id}/replay` republishes it
  under its original id (consumer dead letter) or resets the original outbox row (relay dead letter).

## Decisions
- The `processed_events` pre-check runs only when the subclass overrides `prepare`
  (`type(self).prepare is not BaseEventConsumer.prepare`); other consumers keep one transaction and no extra round-trip,
  and fakes without `Database.fetchval` keep working — source: contracts.md "Only called when processed_events has no
  row"; `tests/integration/test_redis_consumer_retries.py:47-56` fake database has no `fetchval`.
- The pre-check is a plain read on the pool (`self.database.fetchval`), not a lock; the claim inside the transaction
  stays the only idempotency guarantee, so a race costs at most one extra `prepare` call (which contracts.md requires to
  be idempotent) — source: `base_consumer.py:258-271`.
- Pre-check failures take the same path as handler failures (inside `_handle_once`, re-raised to `_process_message`) —
  source: `base_consumer.py:217-231` single error path.
- `prepare` runs inside the consumer span opened at `base_consumer.py:246`, and the processing-time histogram includes
  it (timer starts before the pre-check), so traces and dashboards show the I/O time — source: `base_consumer.py:245-283`.
- `handle_event` stays abstract: a consumer that uses `prepare` still declares `handle_event` (its `handle_prepared`
  may call it) — source: contracts.md "handle_event ... unchanged".
- Only non-header keys are masked, and UUID substrings survive: `mask_pii` turns the demo tenant id
  `00000000-0000-0000-0000-000000000001` into `****-****-****-0000-****-****-****-0001` and also corrupts random UUIDs
  (`CARD_PATTERN`, `shared/security/redaction.py:24`, verified locally), which would give a replayed event a new
  `event_id` (double processing), an invalid tenant and broken payload ids (`call_job_id`, `customer_id`). UUIDs are not
  PII — source: contracts.md "`event_id`, `event_type`, `tenant_id` columns stay raw for replay lookup";
  `docs/CONTRACTS.md:250-252`. This refines contracts.md's `mask_pii(redact_secrets(envelope))` (see Q5).
- `UUID_PATTERN = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"` (hyphenated 8-4-4-4-12
  only); hyphen-less digit runs are still masked — source: `DomainEvent` ids are `str(uuid4())`,
  `shared/events/domain_event.py:32-33`.
- `DEAD_LETTER_HEADER_FIELDS` = `event_id, event_type, schema_version, occurred_at, source_service, tenant_id, call_id,
  tool_invocation_id, correlation_id, causation_id, trace_context` (the `DomainEvent` fields except `payload`,
  `shared/events/domain_event.py:59-77`); unknown top-level keys of a broken relay envelope are masked.
- `mask_dead_letter_value` / `mask_dead_letter_envelope` live in `shared/events/base_consumer.py` and
  `services/outbox_relay/repository.py` imports them, because T04 owns only those two source files — source: workflow.md
  File ownership W1.
- Masking in `insert_dead_letter` (a repository function) is accepted because contracts.md names that function as the
  masking point and `relay.py` is outside T04's ownership — source: contracts.md "Dead letters (T04)".
- Replay trade-off: a consumer dead letter is republished from the masked stored envelope, so a replayed event that
  needs PII (e.g. `notification.requested.recipient`) reaches the consumer masked and fails visibly there; relay dead
  letters are unaffected (replay resets the raw `outbox_events` row, `services/api_service/admin/service.py:52-58`) —
  source: P11 vs `docs/CONTRACTS.md:252`; follow-up in Q1.
- `docs/CONTRACTS.md` is append-only in this wave, so the golden rule 4 amendment is written inside the appended T04
  section, not in the rule itself — source: workflow.md "Append-only in every wave"; decisions.md shared hotspot line.

## Contracts
Consumer interface (`shared/events/base_consumer.py`; importers later: `services/notification_service/consumer.py`
(T09), `services/post_call_processor/consumer.py` (T11, T14, T15)):
```python
class BaseEventConsumer(ABC):
    async def prepare(self, event: DomainEvent) -> Any:
        """No open transaction, no row lock, before the processed_events claim.
        Called only when processed_events has no (consumer_name, event_id) row.
        Must be idempotent (may run again on redelivery). May do network I/O (pass a timeout).
        Raising follows the normal retry -> dead-letter path."""
        return None

    async def handle_prepared(self, event: DomainEvent, connection: asyncpg.Connection, prepared: Any) -> None:
        """Inside the consumer transaction, after the claim. Default: the old single hook."""
        await self.handle_event(event, connection)

    @abstractmethod
    async def handle_event(self, event: DomainEvent, connection: asyncpg.Connection) -> None: ...  # unchanged
```
Processing order per interested event (`_handle_once`, inside the consumer span):
```
prepare overridden?
  no  -> BEGIN; claim; handle_prepared(event, conn, None) (= handle_event); COMMIT          -- as today
  yes -> SELECT 1 FROM processed_events WHERE consumer_name = $1 AND event_id = $2          -- pool, no tx
         raises    -> re-raise (R7)
         row       -> return "duplicate"
         no row    -> prepared = await prepare(event)                                       -- no tx
                      BEGIN; claim (INSERT ... ON CONFLICT DO NOTHING RETURNING event_id)
                        None -> return "duplicate" (prepared discarded)
                        id   -> await handle_prepared(event, conn, prepared); COMMIT; "success"
any exception -> span error, re-raise -> _process_message: remember error, outcome "retry", no ack
```
Dead-letter masking (`shared/events/base_consumer.py`; callers `BaseEventConsumer._dead_letter`,
`services/outbox_relay/repository.py::insert_dead_letter`):
```python
UUID_PATTERN = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
DEAD_LETTER_HEADER_FIELDS = frozenset({
    "event_id", "event_type", "schema_version", "occurred_at", "source_service", "tenant_id",
    "call_id", "tool_invocation_id", "correlation_id", "causation_id", "trace_context",
})

def mask_dead_letter_value(value: Any) -> Any:
    """mask_pii(value), but UUID substrings inside strings are kept (text between UUID matches goes through
    mask_pii_text); secret-key values stay '***', PII-name-key values stay first letter + '***'."""

def mask_dead_letter_envelope(envelope: dict) -> dict:
    """{header keys: unchanged} | mask_dead_letter_value({every other key: value})"""
```
Stored rows (`dead_letter_events`, schema unchanged, `db/migrations/001_initial_schema.sql:195-204`):
```
consumer dead letter, parsed:   envelope = mask_dead_letter_envelope(event.model_dump(mode="json"))
consumer dead letter, unparsed: envelope = {"raw": mask_dead_letter_value(raw_data)}
relay quarantine:               envelope = mask_dead_letter_envelope(env) if isinstance(env, dict) else mask_dead_letter_value(env)
columns consumer_name, event_id, event_type, tenant_id, error_message: unchanged
dead-letter stream copy (publish_dead_letter raw_data): json.dumps(masked envelope) | mask_dead_letter_value(raw_data)
  -- computed before the INSERT; published in the existing finally block
```
`docs/CONTRACTS.md` appended section "Consumer prepare step and masked dead letters (001-architecture-revamp T04)":
the interface and processing order above; "Amends golden rule 4: for network I/O override `prepare` +
`handle_prepared`; `handle_event` stays the default hook"; dead letters stored and streamed masked (header keys and
UUIDs kept); the replay trade-off sentence. No migration (T04 reserves none), no event, route or job change.

## Changes
1. `docs/CONTRACTS.md` — append the T04 section above (interface, processing order, golden-rule-4 amendment, masked
   dead letters, replay trade-off); no migration row.
2. `shared/events/base_consumer.py` — add `prepare`, `handle_prepared`, private `_prepare_is_overridden()` and
   `_already_processed(event)` (pre-check SQL in Contracts); restructure `_handle_once` to the processing order above
   (span and timer cover the pre-check and `prepare`); add `UUID_PATTERN`, `DEAD_LETTER_HEADER_FIELDS`,
   `mask_dead_letter_value`, `mask_dead_letter_envelope`; `_dead_letter` computes the masked envelope and stream text
   before its `try`, INSERTs the masked envelope and publishes the masked text in the `finally`; update the module
   docstring's "A child class only has to say" list. Modelled on the existing `_handle_once` and
   `services/audit_writer/repository.py:31` (`mask_pii` use).
3. `services/outbox_relay/repository.py` — `insert_dead_letter` stores the masked envelope per Contracts (imports from
   `shared.events.base_consumer`); update its docstring.
4. `tests/test_base_consumer.py` (new) — TP01-TP18, fakes only, no Docker.
5. `tests/test_outbox_relay_repository.py` (new) — TP19-TP20, fakes only, no Docker.
6. `tests/test_masked_dead_letter_replay.py` (new) — TP21-TP22, fakes only, no Docker (see Q6).

Fakes for `tests/test_base_consumer.py`: `FakeDatabase` exposes only `transaction()` and `execute()`; the variant used with preparing consumers adds `fetchval`
(the pre-check, backed by the committed `processed_events` set). Both count transactions opened;
its transaction buffers writes and commits them on a clean exit, discards them on an exception. `FakeEventBus` records
`acknowledge`, `publish_dead_letter` and serves `claim_messages`. Outcome labels are read from
`shared.telemetry.metrics.EVENTS_CONSUMED` samples (`REGISTRY.get_sample_value`), before/after deltas.

## Edge cases
- **E1** Same event delivered twice to a preparing consumer → second delivery: pre-check hit, `prepare` not run (R2).
- **E2** Two workers race: both pre-checks miss, both `prepare`, one claim wins → loser discards its result, no second
  business write (R4).
- **E3** Provider down in `prepare` → retry with back-off, dead letter after the last delivery, error text kept (R5).
- **E4** DB error in `handle_prepared` after a successful send in `prepare` → rollback, `prepare` runs again next time
  (must be idempotent; T09 / T11 own their provider idempotency keys) (R6).
- **E5** Database down at the pre-check → retry path, `prepare` not run (R7).
- **E6** Existing consumer (audit writer): new event, duplicate event and failing event → same transactions, outcomes
  and acknowledgements as today (R8).
- **E7** Envelope with the demo tenant id and UUID payload ids → ids unchanged after masking (R10, R11, R16).
- **E8** Secret key holding a UUID (`{"api_key": "<uuid>"}`) → `***`; a 32-digit run without hyphens is masked (R10).
- **E9** Nested PII: `payload.messages[*].content` with a phone, `payload.customer.customer_name` → masked (R10).
- **E10** Broken relay envelope with top-level `api_token` and `customer_name` keys → `***` and `B***` (R11, R13).
- **E11** Unparseable stream message containing a phone and an event id → stored and streamed masked, id kept,
  acknowledged (R12, R14).
- **E12** Poison relay envelope that is a JSON string or list, not a dict → masked value (R13).
- **E13** Saving the dead letter fails (DB down) → masked stream copy, message stays pending, outcome `left_pending` (R15).
- **E14** Parsed event with no `tenant_id` → tenant column NULL (`known_tenant_uuid`), envelope still masked (R9).

## Test plan
TDD order: contracts and pure logic first, then service, then entry point. One row = one test.
- **TP01** (R10, R11, E7, E9) `mask_dead_letter_envelope` on an envelope with tenant `00000000-0000-0000-0000-000000000001`, a UUID `call_id`, and payload `{customer_phone: "+15551234567", customer_name: "Bob Smith", recipient: "bob@example.com", call_job_id: <uuid>, messages: [{content: "call me on +15557654321"}]}` → every header key equal to the input; payload phone `+1555***4567`, name `B***`, e-mail `b***@example.com`, `call_job_id` unchanged, nested phone masked; input dict not mutated · `tests/test_base_consumer.py`
- **TP02** (R10, E8) `mask_dead_letter_value({"api_key": <uuid>, "token": "abc"})` → both `***`; a dict without UUID strings equals `mask_pii(dict)`; `"ref 12345678901234567890123456789012"` (32 digits, no hyphens) differs from the input; text `"call <uuid> at +15551234567"` keeps the UUID and masks the phone · `tests/test_base_consumer.py`
- **TP03** (R11, E10) Envelope `{"event_id": <uuid>, "api_token": "abc", "customer_name": "Bob Smith", "payload": {}}` → `api_token` `***`, `customer_name` `B***`, `event_id` unchanged · `tests/test_base_consumer.py`
- **TP04** (R16, E7) `DomainEvent.from_dict(mask_dead_letter_envelope(event.model_dump(mode="json")))` → same `event_id`, `event_type`, `tenant_id`, `call_id` as the original event · `tests/test_base_consumer.py`
- **TP05** (R1, R8, E6) Audit-writer regression: `AuditWriterConsumer` with the fakes; `_process_message` of one event → one committed audit row, exactly one `transaction()` opened, message acknowledged, `EVENTS_CONSUMED{audit-writer, <type>, success}` +1; same event again → still one audit row, one more transaction, acknowledged, `duplicate` +1 · `tests/test_base_consumer.py`
- **TP06** (R8, E6) Audit-writer regression error path: event without `tenant_id` → no committed audit row or `processed_events` key, not acknowledged, `retry` +1; `_dead_letter_pending_message` for it (`claim_messages` returns it, `delivery_count=4`) → one dead-letter row whose `error_message` names `MissingEventTenantError`, acknowledged, `dead_letter` +1 · `tests/test_base_consumer.py`
- **TP07** (R1) A consumer that only implements `handle_event`: `await consumer.prepare(event)` returns `None`, and `handle_prepared(event, conn, None)` writes the same committed row as `handle_event` · `tests/test_base_consumer.py`
- **TP08** (R3) Preparing consumer whose `prepare` returns `{"provider_id": "p-1"}` and stores the fake database's open-transaction count at call time; `handle_prepared` writes `prepared` → committed row `{"provider_id": "p-1"}`, count seen by `prepare` was 0, `processed_events` key committed, acknowledged, `success` +1 · `tests/test_base_consumer.py`
- **TP09** (R2, E1) Same preparing consumer, committed `processed_events` already holds the key → `prepare` counter 0, no transaction opened, no business row, acknowledged, `duplicate` +1 · `tests/test_base_consumer.py`
- **TP10** (R4, E2) Pre-check finds no row but the fake claim returns `None` (the other worker) → no committed business row, `prepare` ran once, acknowledged, `duplicate` +1 · `tests/test_base_consumer.py`
- **TP11** (R5, E3) `prepare` raises `RuntimeError("provider down")` → no transaction opened, no committed key, not acknowledged, `retry` +1; then `_dead_letter_pending_message` with `delivery_count=4` → one dead-letter row whose `error_message` contains `provider down`, acknowledged · `tests/test_base_consumer.py`
- **TP12** (R6, E4) `handle_prepared` raises on the first delivery only → after delivery 1 the committed state has no `processed_events` key and no business row, not acknowledged; after delivery 2: `prepare` counter 2, exactly one committed business row, acknowledged · `tests/test_base_consumer.py`
- **TP13** (R7, E5) Fake `fetchval` raises `OSError("db down")` → `prepare` counter 0, no transaction opened, not acknowledged, `retry` +1 · `tests/test_base_consumer.py`
- **TP14** (R9, R14) Dead-letter of a parsed `notification.requested` event with a phone and e-mail → stored envelope equals `mask_dead_letter_envelope(event.model_dump(mode="json"))` and contains neither raw value; `event_id`, `event_type` and tenant arguments raw; the stream copy parses as JSON equal to the stored envelope · `tests/test_base_consumer.py`
- **TP15** (R9, E14) Dead-letter of a parsed event without `tenant_id` and with a phone in the payload → tenant argument `None`, stored envelope has no raw phone · `tests/test_base_consumer.py`
- **TP16** (R12, R14, E11) `_process_message` with unparseable `'{"event_id": "<uuid>", "customer_phone": "+15551234567"'` → stored envelope `{"raw": ...}` without `+15551234567` but with the UUID, stream copy the same text, acknowledged · `tests/test_base_consumer.py`
- **TP17** (R15, E13) Fake `execute` raises during `_dead_letter_pending_message` → `publish_dead_letter` received text without the raw phone, message not acknowledged, `left_pending` +1 · `tests/test_base_consumer.py`
- **TP18** (R8) A consumer that does not override `prepare`, with a fake database that has no `fetchval`, processes an event successfully (no read outside the transaction) · `tests/test_base_consumer.py`
- **TP19** (R13, E10) `insert_dead_letter` with a fake connection recording `execute` arguments and a dict envelope carrying a phone and a top-level `customer_name` → stored envelope equals `mask_dead_letter_envelope(...)`, header keys `event_id`, `tenant_id`, `call_id` unchanged; `consumer_name`, `event_id`, `event_type`, `tenant_id` arguments unchanged · `tests/test_outbox_relay_repository.py`
- **TP20** (R13, E12) `insert_dead_letter` with envelope `"call +15551234567"` and with `["+15551234567"]` → stored value equals `mask_dead_letter_value(...)` of it, raw phone absent · `tests/test_outbox_relay_repository.py`
- **TP21** (R16) Consumer replay of a masked dead letter: `services.api_service.admin.service.replay_dead_letter` with repository fakes like `tests/test_admin_dead_letter_replay.py` and an envelope from `mask_dead_letter_envelope` → `replay_method == "republished"`, `result["event_id"]` and the published event's `event_id` and `tenant_id` equal the original · `tests/test_masked_dead_letter_replay.py`
- **TP22** (R16) Relay replay of a masked dead letter (consumer `outbox-relay`) → `replay_method == "outbox_reset"`, `result["event_id"]` equals the original id, the reset used the raw `event_id` column · `tests/test_masked_dead_letter_replay.py`

- **TP23** (R3) Preparing consumer returns a sentinel object; handle_prepared records whether it received the exact same object → committed True · `tests/test_base_consumer.py`
- **TP24** (R10) Mask JSON scalars (null, booleans, numbers, empty string), mixed nested lists, and a UUID under customer_name → scalars unchanged, phone masked, UUID name first letter + ***, input unchanged · `tests/test_base_consumer.py`
- **TP25** (R5) Failing preparing consumer driven by due pending entries through reclaim_pending_messages → prepare runs exactly 1 + consumer_max_retries times, no early ack, next reclaim dead-letters once with remembered error and acks · `tests/test_base_consumer.py`

## Out of scope
- Moving notification delivery (T09) or post-call I/O (T11, T14, T15) into `prepare` — they build on this hook.
- Changing `services/api_service/admin/service.py` replay to read the raw `outbox_events.envelope` — see Q1.
- Fixing `CARD_PATTERN` so it stops matching UUIDs in the audit log (`shared/security/redaction.py:24`) — see Q3.
- Masking `dead_letter_events.error_message` — see Q4.
- `ARCHITECTURE_REVIEW.md` F14 / S7 status rows — T17.

## Open questions
- **Q1** Should consumer replay use the raw envelope? `services/api_service/admin/*` is outside T04's ownership — default:
  accept the trade-off in Decisions now; a follow-up changes `replay_dead_letter` to prefer `outbox_events.envelope` for
  the dead letter's `event_id` while the published row still exists (`services/outbox_relay/cleanup.py:40` deletes it
  after `KEEP_PUBLISHED_DAYS`) and fall back to the masked envelope — blocks: nothing.
- **Q2** Should the dead-letter stream copy (`publish_dead_letter`, `base_consumer.py:303-304`) be masked too? P11 names
  the table only — default: yes (R14), because the stream holds the same data, is bounded at 10 000 entries and nobody
  replays from it — blocks: nothing (default applied).
- **Q3** `mask_pii` corrupts UUIDs (`CARD_PATTERN`) in the audit log payload as well; `redaction.py` is not owned in W1 —
  default: T04 works around it locally (R10) and T17 records the bug — blocks: nothing.
- **Q4** `error_message` may quote PII from an exception text — default: left raw (P11 names the envelope) — blocks: nothing.
- **Q5** contracts.md writes the rule as `mask_pii(redact_secrets(envelope))` on the whole envelope, which corrupts the
  ids replay needs — default: header keys raw, other keys masked with UUIDs kept (R10, R11); recorded as an `OPEN:` line
  in decisions.md for the feature owner to align contracts.md — blocks: nothing (default applied).
- **Q6** The replay rows (TP21, TP22) test `admin/service.py`, whose test file `tests/test_admin_dead_letter_replay.py` is
  outside T04's allowed files — default: a new `tests/test_masked_dead_letter_replay.py`; merge into the existing file
  later if the owner prefers one file per module — blocks: nothing.
- **Q7** `prepare` runs in the single consumer loop (`base_consumer.py:106-118`), so a hanging `prepare` stalls the
  consumer — default: the base class adds no deadline; every override must pass a provider timeout
  (`.claude/rules/python-services.md` "always pass a timeout"), checked in the T09 / T11 specs — blocks: nothing.

## Verification
The exact commands, from `.claude/CLAUDE.md` § Verify, that prove this spec is done.
```
cd /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-04
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/test_base_consumer.py tests/test_outbox_relay_repository.py tests/test_masked_dead_letter_replay.py tests/test_admin_dead_letter_replay.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m ruff check services shared scripts tests
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/check_repository_structure.py
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests -q --ignore=tests/integration
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python -m pytest tests/integration/test_redis_consumer_retries.py -q
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/verify_repository.py --coverage
bash .claude/scripts/repo-checks.sh /Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.claude/worktrees/001-architecture-revamp-04 e71dc9b
# After merge, from the main checkout only (every consumer runtime changed):
docker compose up -d --build outbox-relay call-lifecycle post-call-processor usage-metering billing notification audit-writer event-telemetry workflow-engine task-queue && docker compose ps
/Users/lakshay.goyal/Desktop/Learning/profile/voice_agent/.venv/bin/python scripts/demo_call.py
```
