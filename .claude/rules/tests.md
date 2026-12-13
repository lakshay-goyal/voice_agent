---
paths:
  - "tests/**/*.py"
---

# Test rules

- One file per module under test: `tests/test_<module>.py`, with a module docstring saying what it proves and whether Docker is needed. Set `os.environ.setdefault("TELEMETRY_ENABLED", "false")` before imports, like the siblings.
- Async code runs via `asyncio.run(...)` inside the test function.
- Name tests for the business scenario: `def test_second_delivery_of_usage_event_bills_once():`.
- Assert what a caller can observe: return value, rows written, event saved to the outbox, HTTP status and body, raised feature exception. Never assert that a mock was called.
- Every tenant-facing behaviour has a wrong-tenant test; every consumer has a duplicate-delivery test.
- Fakes are small `class Fake...` in the test or the repo's in-memory implementations; no real network.
- Tests needing Postgres/Redis skip when unreachable; container tests live in `tests/integration/` behind a module-level `pytestmark = pytest.mark.skipif(...)`.
- A test is never deleted or skipped to make a check pass.
