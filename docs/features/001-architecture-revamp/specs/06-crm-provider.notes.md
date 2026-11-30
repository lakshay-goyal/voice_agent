# Notes — Spec 06 CRM provider (T06)

Facts from `feat/workflow-alignment` @ e71dc9b. Every line verified by opening the file.

## What exists today (the write half lives inside one service)
- `services/post_call_processor/crm/base.py:14-15` `CrmUnavailableError` ("timeout, connection error, 5xx").
- `services/post_call_processor/crm/base.py:18-26` `CallOutcomeRecord(call_id, customer_phone, intent, resolution_status, summary)` frozen dataclass.
- `services/post_call_processor/crm/base.py:29-38` `CrmUpdater.record_call_outcome(tenant_id: str, store_id, record) -> bool`; True = saved, False = CRM does not know store/customer.
- `services/post_call_processor/crm/mock_http_updater.py:10-17` status table: 200/201 → True; 404 → False; other 4xx → False (permanent, no retry); 408/429/5xx/network/timeout → `CrmUnavailableError`.
- `mock_http_updater.py:28` `CRM_TIMEOUT_SECONDS = 5.0`; `:31` `RETRYABLE_CLIENT_ERRORS = (408, 429)`.
- `mock_http_updater.py:37-39` `build_crm_idempotency_key(call_id) -> f"crm:{call_id}"`.
- `mock_http_updater.py:57` path `/stores/{url_segment(store)}/call-outcomes/{url_segment(call_id)}`; `:58-63` body `{customer_phone, intent, resolution_status, summary}`; `:64` header `Idempotency-Key`.
- `mock_http_updater.py:66-68` span `crm.record_call_outcome` with `tenant_id`, `call.id` (no phone).
- `mock_http_updater.py:70-73` fresh `httpx.AsyncClient(timeout=..., transport=self.transport)` per call; `transport` only for tests (`:53-54`).
- `mock_http_updater.py:75-83` log "CRM unreachable" extra `tenant_id, call_id, error_type` (no phone).
- `mock_http_updater.py:103-105` `is_permanent_rejection(status)`.
- `services/post_call_processor/crm/in_memory_updater.py:13-15` always returns True (does not model "unknown customer").
- `services/post_call_processor/crm/disabled_updater.py:9-10` returns False.
- `services/post_call_processor/crm/factory.py:18` `SUPPORTED_CRM_PROVIDERS = ("mock_http", "memory", "disabled")`; `:22` `settings.crm_provider.strip().lower()`; `:29-31` `ValueError` listing allowed values.
- No CRM read anywhere: in-call reads go through `CommerceProvider.find_customer_by_phone` (`shared/commerce/base.py:41-42`, `services/api_service/tools/lookup_commerce_customer.py:24`).

## Settings (reused, no new field)
- `shared/config.py:150-152` `crm_provider: str = "mock_http"`, `crm_base_url: str = "http://localhost:8130"`.
- `.env.example:48-51` `CRM_PROVIDER=mock_http`. Compose sets `CRM_BASE_URL: http://commerce-mock:8130` (`docker-compose.yml:307`).

## Commerce-mock (the local twin, unchanged)
- `services/commerce_mock/routes.py:123-131` `GET /stores/{store_id}/customers?phone=`: unknown store → 404 (`require_store` :78-80), unknown phone → 404, else the customer dict.
- Customer dict = `customer_id, name, phone, email, loyalty_tier` (`store_data.py:51-81`, `:151-167`) plus `orders` list (`store_data.py:247-253`). No tags field, no outcome field.
- `routes.py:148-160` `PUT /stores/{s}/call-outcomes/{call_id}`: body model `CallOutcomeRequest` :53-59 (`customer_phone` 4-32 chars, `intent` 1-64, `resolution_status` 1-64, `summary` ≤ 4000) → 422 on violation; unknown customer → 404; else `{call_id, created}` 200.
- `routes.py:163-167` `GET /stores/{s}/call-outcomes?phone=` → `{"call_outcomes": [...]}` (200 even when empty; 404 only for unknown store).
- `store_data.py:277-285` `save_call_outcome` keyed by call id (dict: re-PUT keeps the entry's original position).
- `store_data.py:287-293` `list_call_outcomes` returns oldest first (dict insertion order), filtered by `customer_phone`.
- `store_data.py:196-201` every method takes the store id first: one store never sees another store's data. Demo stores `acme-store`, `globex-store` (`:18-19`). Alice `+15550000001` acme (`:56`), Grace `+15550200001` globex (`:156`).
- `services/commerce_mock/main.py:65` `access_log=False` because lookup URLs carry phone numbers.

## Reference provider pattern
- `shared/commerce/base.py:1-15` docstring: tenant_id + store_id on every method; store id resolved from OUR database (`tenant_integrations`), never from the caller/LLM.
- `shared/commerce/mock_http_provider.py:19` `COMMERCE_TIMEOUT_SECONDS = 3.0` (live path).
- `shared/commerce/mock_http_provider.py:25-30` `url_segment(value)` = `quote(value, safe="")` (reusable from shared).
- `shared/commerce/mock_http_provider.py:62-65` phone in query params, "we never log it".
- `shared/commerce/mock_http_provider.py:89-100` GET mapping: 404 → None; any other ≥ 400 → `CommerceUnavailableError`.
- `shared/commerce/factory.py:16-24`, `shared/task_queue/factory.py:15-24` plain `if` factory + `ValueError`.
- `shared/commerce/__init__.py:1-26` package docstring lists files + `__all__`.

## PII helpers
- `shared/security/redaction.py:66-72` `mask_pii_text` (emails `a***@x.com`, phones `+1555***0001`).
- `.claude/rules/python-services.md`: phones/emails go through redaction before logging; network calls always pass a timeout.
- `shared/telemetry/logging_setup.py:73-74` `get_logger` = `logging.getLogger` → pytest `caplog` sees the records.

## Tests to model on
- `tests/test_post_call_crm.py:74-79` in-process commerce-mock: `FastAPI()` + `include_router(commerce_mock_router)` + `app.state.store_data = StoreData()` + `httpx.ASGITransport(app=app)` (lifespan not needed).
- `tests/test_post_call_crm.py:106-112` `httpx.MockTransport` raising `httpx.ConnectError`.
- `tests/test_commerce_provider.py:27-28` tenant UUID constants.

## Contracts (feature contracts.md "Shared provider interfaces")
- `CrmContact(external_id, name, email, tags: tuple[str,...], last_outcome)`, `CallOutcomeRecord` (same fields as today),
  `CrmProvider.find_contact(tenant_id: UUID, store_id, phone) -> CrmContact | None`,
  `.record_call_outcome(tenant_id: UUID, store_id, record) -> bool`, `create_crm_provider(settings)`; values `mock_http|memory|disabled`.
- `docs/CONTRACTS.md:140-154` "Shared interfaces" table (last row = CRM updater :154); signatures list :156-168.
- Contract gap: contracts.md does not say how `tags` / `last_outcome` are filled from the commerce-mock (it has `loyalty_tier`, no tags) → spec decisions.

## Callers (NOT changed here)
- `services/post_call_processor/processor.py:134` `update_crm` → T11 switches to `CrmProvider`.
- In-call tool `lookup_crm_contact` → T12 (result exposes `email_masked`, `tags`, `last_outcome`).
