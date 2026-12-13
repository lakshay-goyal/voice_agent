# Notes — T14 LLM call analyzer

Facts from `feat/workflow-alignment` @ e71dc9b plus the Contracts of specs 07 (`shared/llm`) and 11 (post-call split).

## Analyzer seam
- `services/post_call_processor/analysis/base.py:63-68` `CallAnalyzer.analyze(facts: CallFacts) -> CallAnalysis` (async "so a future LLM implementation can call an API").
- `base.py:41-50` `CallFacts(outcome, ended_reason, provider_summary, lines, tool_names, callback_booked, ticket_created)` — no ids, no customer contact details (`call_context.py:113-127` "no customer contact details on purpose"); lines may still contain spoken phones / e-mails.
- `base.py:54-60` `CallAnalysis(intent, resolution_status, summary (never empty), needs_callback)`.
- `base.py:16-25` outcome constants and `RESOLUTION_RESOLVED|UNRESOLVED|TRANSFERRED|CALLBACK_SCHEDULED|FAILED`; `:28-29` roles `user` / `assistant`.
- `analysis/factory.py:14-24` `SUPPORTED_CALL_ANALYZERS = ("keyword",)`, `create_call_analyzer(settings)` strips + lowercases `call_analyzer_provider`, else `ValueError`.
- `shared/config.py:145-147` `call_analyzer_provider: str = "keyword"` (comment lists only keyword; config is append-only this wave).

## Keyword rules
- `keyword_analyzer.py:39` `INTENT_OTHER = "other"`; `:53-67` `INTENT_RULES` intents: refund, order_status, product_question, support, human_request, callback_request, general_question (+ other) — 8 intent values in total.
- `keyword_analyzer.py:103-116` `decide_resolution`: failed → failed; transferred → transferred; callback booked → callback_scheduled; ticket created → unresolved (no callback); transfer tool or unresolved phrase → unresolved + callback; else resolved. The first four branches are facts, not judgement.
- `keyword_analyzer.py:119-133` `KeywordCallAnalyzer.analyze` never raises.
- `summary.py:44-46` `customer_text`; `:49-54` `shorten(text, max)` collapses whitespace and adds "..."; `:57-79` `build_summary` — provider summary (stripped) wins, else generated; never empty.
- `tests/test_post_call_analysis.py` tests detect_intent, decide_resolution, sounds_unresolved, build_summary, factory (keyword + unknown) — regression for any refactor.

## Caller (T11)
- Spec 11 R6: the analysis `prepare` (no transaction, no lock) calls `analyzer.analyze(build_call_facts(...))` on `create_call_analyzer(settings)`; result used in `handle_prepared`. T14 changes nothing outside `analysis/`.
- An exception from `analyze` in `prepare` → retry → dead letter of the analysis event (T04 R5). So the analyzer must not raise for LLM trouble.
- T04 Q7: no deadline around `prepare`; T07 caps one LLM call at 3 attempts × 15 s + 2 × 10 s = 65 s worst case.
- Spec 11 `call.post_processed.summary`, notifications and the CRM record use `CallAnalysis.summary`; `calls.summary` is only filled when empty (`repository.py:137`). A CRM rejects too-long summaries (422 → `False`, `crm/mock_http_updater.py:13-16`).

## LLM client (T07 contract)
- `shared/llm/base.py`: `LlmClient.complete_json(system, user, schema, max_tokens) -> dict`; `LlmUnavailableError` (network, timeout, 4xx/5xx after retries, auth); `LlmResponseError` (refusal, max_tokens cut-off, bad JSON, schema mismatch incl. enum).
- `check_request` → `ValueError` for: top level not object, keyword outside {type, properties, required, additionalProperties, enum, items, description}, object without `additionalProperties: false`, required name not declared, `max_tokens < 1`, blank user. No `maxLength` → length caps are client-side.
- `FakeLlmClient(scripted_replies=None, fail_with=None)`: check_request → fail_with → scripted reply validated (`LlmResponseError` when invalid) → default reply (first enum value, `"fake <name>"` strings, False).
- `create_llm_client(settings)`: `llm_provider` fake (default) | anthropic (needs `llm_api_key`, else ValueError at start-up). Settings `llm_model="claude-haiku-5-5"`, `llm_timeout_seconds=15.0`.
- Adapter: structured outputs, `effort: "low"`, thinking adaptive (Haiku 5.5 thinking on by default, counts toward `max_tokens`; `stop_reason: max_tokens` → `LlmResponseError`). Never copies API error text into exceptions; never logs content.
- claude-api skill: classification ~256 `max_tokens`, but thinking + a summary need headroom; prefill removed — use structured outputs; untrusted text stays in the user turn.

## PII
- `shared/security/redaction.py:66-72` `mask_pii_text` masks cards (`:24`), e-mails (`:23`), phones (`:27`, formatted `:30`); names are masked only by key (`:75-79`, `:82-97`), not inside free text. `CARD_PATTERN` also rewrites hyphenated UUIDs (T04 Decisions) — irrelevant for transcript text.
- `.claude/rules/python-services.md`: phones / e-mails through redaction before logging; CONTRACTS golden rule 8.

## Ownership
- workflow.md W3: T14 owns `post_call_processor/analysis/*` only; append-only `docs/CONTRACTS.md`, `shared/config.py`, `.env.example`; T17 owns `docker-compose.yml` (LLM passthrough) and README §7.
- `docs/CONTRACTS.md:153` analyzer interface row (`KeywordCallAnalyzer` only); `:279` A9 row; `:285` settings line.
