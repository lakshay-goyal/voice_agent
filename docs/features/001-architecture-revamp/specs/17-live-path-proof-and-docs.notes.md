# Notes — T17 Live-path proof and docs

Facts read on `feat/workflow-alignment` @ e71dc9b (pre-wave code) plus specs 01-16. Paths relative to the repo root.

## Demo script (`scripts/demo_call.py`)
- Env constants via `os.getenv` :31-34 (SIMULATOR_URL, COMMERCE_MOCK_URL, SCHEDULER_URL, INTERNAL_API_TOKEN); `.claude/scripts/repo-checks.sh` check `settings-not-environ` fails ADDED `os.getenv` lines under `scripts/` → new values must come from `get_settings()` or constants.
- `ACME_LINE = "+15550000001"` :36; `WAIT_AT_MOST_SECONDS = 120` :40; `FINISHED_STATUSES` :41; reasons :44-51.
- Helpers: `as_list` :60, `tenant_client` :71, `schedule_call` :79, `trigger_inbound_call` :88 (simulator `/simulate/inbound`), `wait_for_calls` :123 (waits until ALL new calls of the tenant are finished), `wait_until` :150.
- Checks: transfer :167, campaign :177, commerce :189, no-answer redials :201, recording :231, tenant isolation :261, billing :272 (scheduler `POST /jobs/close_billing_period/run` with `X-Internal-Token` :285-290).
- `main` :315-390: seeds, schedules 3 acme outbound + 1 inbound + transfer + campaign(2) + commerce; `acme_expected = 8` :346-348; exit 1 when a check fails :389-390.
- No check today for post-call events, CRM, notifications, missing report (context.md "demo + tests").

## Seed (`scripts/seed_data.py`)
- `ALL_NINE_TOOLS` :36-46 (no `lookup_crm_contact`); used in both seeds :65, :131. Docstring "all 9 tools" :4.
- `ensure_default_agent_config` :220-227 = `create_or_find` by name + `POST /agent-configs/{id}/activate`; an existing config is never updated → a new tool in the list never reaches existing demo configs.
- Update route is `PUT /api/agent-configs/{id}` (`services/api_service/agent_configs/routes.py:78`), body `AgentConfigUpdate.enabled_tools` (`schemas.py:23-32`, "a change creates a new version").
- Catalog source of truth: `shared/voice/tool_catalog.py` `ALL_TOOL_NAMES` (imported by `tools/registry.py:20`); T12 adds `lookup_crm_contact` there (spec 12 Changes 3).
- acme customers: Alice +15550000001, Bob +15550000002, Carol +15550000003 (`seed_data.py:95-113`).

## Commerce-mock CRM data
- `services/commerce_mock/store_data.py:56-77` acme-store customers +15550000001/2/3 and +15550100001 → Alice's CRM lookup is `found: true`.

## Compose (`docker-compose.yml`)
- Anchor `x-python-service` :16-44, `env_file: .env` :18, `common-env` :19-41 (no APP_ENV, LLM_PROVIDER, CRM_BASE_URL).
- `api` :168-186 env only `<<: *common-env` + SERVICE_NAME (T12 Q2: no CRM_BASE_URL).
- `scheduler` :188-204 depends_on migrate, redis, call-dispatcher, billing (no notification; T09 Q1).
- `post-call-processor` sets `CRM_BASE_URL: http://commerce-mock:8130` :307.
- `notification` :327-333; `mailpit` :108-110 ports 8025 (web/API) + 1025 (SMTP); postgres `5440:5432` :66.
- Settings default `database_url = postgresql://voice:voice@localhost:5440/voice_agent` (`shared/config.py:23`), `.env` loaded (`shared/config.py:16`).

## Voice simulator
- `scenarios/factory.py:20-26` `SCENARIO_CLASSES`; `scenario_for_reason` :53-79 order: "no answer", transfer/human, ticket/complaint, order/delay, "no-answer", happy. Tests `tests/test_choose_scenario.py:9-40`.
- `scenarios/order_status.py:15-63` pattern: pure `describe_order` + `play` (ringing, in-progress, tool call, `end_call`).
- `scenarios/base.py:63-105` `end_call` sends `status-update ended` then `end-of-call-report` with summary/transcript/messages; `send_end_of_call_report` :81.
- `webhook_client.py:37-58` body `{"message": {"type", "timestamp" (ms), "call": to_vapi_call(), ...}}`, header `X-Vapi-Secret`; `call_tool` :117-140 decodes `results[0].result`.
- `call_session.py:61-78` `to_vapi_call` = `{id, type, customer: {number}, metadata, phoneNumber: {id, number}}`; message shape `{"role","message","time"}` :110-117.

## API facts the demo reads
- `GET /api/calls/{id}` = `c.*` + `messages`, `tool_invocations`, `artifacts`, `usage` (`calls/repository.py:19-28`, `calls/service.py:29-34`) → `agent_config_id`, `crm_synced_at` (T11), `report_missing_at` (T05), `post_processed_at`, `summary` visible.
- `GET /api/calls/{id}/timeline` = audit_log rows with `event_type` (`calls/repository.py:97`).
- `GET /api/notifications` = `SELECT * FROM notifications` (`admin/repository.py:32-37`): `call_id`, `channel`, `status`, `template`.
- `usage_records.source_key` UNIQUE per tenant, `voice:<call_id>` (`db/migrations/008*.sql:88-100`).
- Status handling: `in-progress` → `call.started` with `started_at` = message timestamp; `forwarding` → `complete_transfer` → `call.transferred`; `ended` → `call.ended` with `ended_at` = message timestamp (`webhooks/call_envelope.py:156-187`).
- Customer summary e-mail body contains the summary (`post_call_processor/notification_templates.py:25-40`); subject is fixed "Summary of your call with us" → not unique across runs.
- Scheduler `POST /jobs/{name}/run` → 409 when already running (`scheduler/routes.py:102-136`); job name `reconcile_calls` (`scheduler/jobs/registry.py:45`).

## Reconcile windows (no setting shortens them below minutes)
- T05: `report_grace_minutes` int default 10 on `updated_at`; forwarding uses `IN_PROGRESS_TIMEOUT_MINUTES = 60` constant (`call_dispatcher/reconciliation.py:35`, spec 05 Decisions).
- T10: poll unknown id (simulator 404) → `unknown` → T05 behaviour (spec 10 R10, R11); 25 polls/run, 20 s budget (R13).

## Docs
- `docs/ARCHITECTURE_REVIEW.md`: §2 intro counts :194-199 (stale: 20 fixed + 7 partly); table :203-234 (F3 :206, F14 :217, F18 :221, F19 :222, F22 :225, F24 :227, F28 :231); §6 :470-488; §8 rows 5 :579, 20 :610, E10 :633, A7-A10 :646-649, A12 :651; §8f :663-717; §9 S7 :744, S16 :753, S18 :755.
- `docs/architecture_insights.html` arrays: STEPS :223-284 (row = [id, phase, title, desc, where[], status, note, gaps[]]); partial rows 5, 20, E10, A8, A9, A12; EVENTS :322-349; BOXES :355-382; FINDINGS :391-422; AUDIT :425-444; GAPS :447-457; TEST_HISTORY :459-461; KPI literal "579" :536, gaps caption :537; render of fixed gaps prints `fix` without "Fix:" (`renderGaps`).
- `README.md` §7 :174-186 (timeout-only reconcile, retention rows only); §5 :154 (T08 checklist), §2 :60 (`CrmUpdater` :71, scheduler "9 named cron jobs" :67).
- `docs/CONTRACTS.md` superseded lines: :122 (call-lifecycle consumes), :135-136 (ended/failed rules), :153-154 (analyzer, CrmUpdater), :168 (nine tool names), :182 (assistant-request), :189 (timestamp dedupe key), :238 / :240 / :244 (scheduler rows), :277-280 (A7-A10), :285 (settings line).
- Existing tests reading docs: none parse CONTRACTS.md; `tests/test_readme.py` created by T08 (spec 08 Changes 16).
- No PyYAML in `requirements*.txt` → compose assertions parse text.

## Hand-offs to T17 (source → item)
- 01 Q1 / decisions: stale-cache window residual. 01 Out of scope: demo + step 5 docs.
- 02 Q1: local twins + migrate not guarded (README §7). 02 Q4: `shared/README.md` secret_guard.
- 03 Out of scope: `voice_simulator/webhook_client.py:5` docstring; F28. 03 Q4 + decisions: CONTRACTS :178/:189 cleanup.
- 04 Q1 masked replay; Q3 CARD_PATTERN corrupts UUIDs in audit; Q4 error_message raw; F14/S7.
- 05 Q1 CONTRACTS :135/:240; Q2 failed + late report unbilled; Q6 dead-lettered `call.report.missing`; G3/G4.
- 06 Q5 `?phone=` in httpx spans; README §2 + `shared/README.md` crm/; G7.
- 07 no live Anthropic test; README §2 + `shared/README.md` llm/.
- 08 G5/S16/S18.
- 09 Q1 compose depends_on; Q6 SMTP thread after timeout; G6/F24.
- 10 Q3 lost `call.started`; Q7 active-forever / simulator restart; F19; demo.
- 11 Q3 put_object no timeout; Q4 stale CRM references (CODEBASE_GUIDE:76, services/README, README:71, tests/README:17,22, commerce_mock/README:25, add-provider SKILL:11); CONTRACTS cleanup; G7/G9/S7.
- 12 Q1 seed enable; Q2 compose CRM_BASE_URL; Q3 no-customer callers; Q6 raw name; CONTRACTS :168; README tool lists.
- 13 Q2/Q4/Q5 orphans and stuck rows; README §7.
- 14 compose LLM passthrough; CONTRACTS :153, :278-279; Q1/Q2/Q3/Q4; Q5 config.py:146 comment.
- 15 post_call_processor/README.md + `__init__.py` fifth handler; G3/E10; demo; Q2 generated summary kept in CRM/e-mail/transcript.
- 16 registry.py description, call_dispatcher/metrics.py label comment, CONTRACTS lines; F18; Q4 dial give-up hazard; Q7 slow-dispatcher race.
