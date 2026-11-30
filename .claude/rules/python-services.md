---
paths:
  - "services/**/*.py"
  - "shared/**/*.py"
  - "scripts/**/*.py"
---

# Python service rules

The golden rules are `docs/CONTRACTS.md` "Golden rules"; style and naming are `docs/CODEBASE_GUIDE.md`. Checkable additions:

- Routes only parse, call one service function and translate feature exceptions to `HTTPException`. Repositories only run parameterised SQL (`$1`), never f-string SQL. Services and handlers hold the logic.
- Each new module and class starts with a docstring that says why it exists; comments explain reasoning, not syntax.
- Consumers with more than one event type use a dispatch table, never an `if/elif` chain on `event_type`.
- A new external dependency is reached through `create_<thing>(settings)`; code never instantiates a vendor class directly and never reads `os.environ` (use `get_settings()`).
- `except Exception:` only at a process boundary that logs and re-raises or records a metric; feature code catches the specific exception.
- No `print(...)`; use `get_logger(__name__)` with `extra={...}`. Phone numbers and emails go through `shared/security/redaction.py` before logging.
- Network calls (httpx, provider SDKs) always pass a timeout.
- Money is `Decimal` in code, `NUMERIC` in SQL, a decimal string in events; never `float`.
