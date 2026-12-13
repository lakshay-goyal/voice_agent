---
name: add-api-feature
description: "Add a tenant-scoped feature or endpoint to api_service: schemas, thin routes, service with feature exceptions and outbox event, SQL-only repository, CONTRACTS entry, tests. Use for /add-api-feature <METHOD /path — purpose> or when asked to add an API route."
argument-hint: "<METHOD /path — what it does>"
---

# add-api-feature

**You are the backend engineer adding one API feature the way `tool_permissions` and `campaigns` do: thin route, logic in the service, SQL in the repository, tenant on every query, written so a beginner can follow it.**

1. **Contract first.** Add the route to `docs/CONTRACTS.md` "API (port 8010)": method, path, role (`require_tenant` read / `require_writer` write), request, response, error statuses, and the event it emits if any (also under "Domain events" + "Who consumes what").
2. **Schemas** `services/api_service/<feature>/schemas.py`: pydantic models with `Field` constraints and `model_validator` for cross-field rules (model: `campaigns/schemas.py`). Money is a decimal string.
3. **Repository** `<feature>/repository.py`: module-level `async def` functions, `tenant_id` the first parameter and in every `WHERE` and `ON CONFLICT`; reads take `Database`, writes take the transaction `connection`. SQL only, parameters only (`$1`), no f-string SQL.
4. **Service** `<feature>/service.py`: module docstring saying why it exists; feature exception classes at the top (`class CampaignNotFound(Exception)`); guards as named functions; a write that other services care about runs `async with database.transaction() as conn:` → repository write → `save_event_to_outbox(conn, DomainEvent(...))`, as `campaigns/service.py` does. Log with `get_logger(__name__)` and `extra={...}`, no phone numbers or emails.
5. **Routes** `<feature>/routes.py`: dependencies, one service call, exceptions → `HTTPException` (missing or other tenant's id → 404, duplicate → 409, rule broken → 422). Register in `services/api_service/main.py` with `include_router`.
6. **Test** `tests/test_<feature>.py` (docstring: what it proves, Docker or not): service logic with fakes, the wrong-tenant case returning 404, each error status via `TestClient`/`httpx.ASGITransport`, and that the event is written with the business row in one transaction. Run § Verify quick.

Reply with files changed, the CONTRACTS lines added, and verify results.
