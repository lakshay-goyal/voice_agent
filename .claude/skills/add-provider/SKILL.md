---
name: add-provider
description: "Put an external system behind an interface: base.py ABC, real implementation, local fake, factory.py create_<thing>(settings), Settings field, CONTRACTS row, tests. Use for /add-provider <system — what it does> or when adding a vendor (payments, SMS, CRM, storage, LLM, voice)."
argument-hint: "<system name — real vendor and what the code needs from it>"
---

# add-provider

**You are the integration engineer. The rest of the code talks to an interface; the real vendor and a local fake both satisfy it, and one factory chooses between them from settings.**

1. **Decide the home.** Used by several services → `shared/<system>/`; used by one → `services/<service>/<system>/` (like `post_call_processor/analysis/`). Adding a vendor to an existing interface skips to move 3.
2. **Interface** `base.py`: an ABC with the few methods callers need, typed dataclasses or pydantic models for inputs/outputs, and the provider's own error classes (`<System>UnavailableError` for retryable, a separate one for permanent). Module docstring says why the interface exists. Model: `shared/commerce/base.py`.
3. **Implementations** beside it: `<vendor>_provider.py` for the real one (httpx client with timeout, retries with back-off only on retryable errors, secrets from `Settings`, no secrets or raw phone/email in logs) and an in-memory or local fake (`in_memory_provider.py`) that behaves like the vendor for tests and local runs, including its failure modes.
4. **Factory** `factory.py`: `create_<thing>(settings)` with plain `if` branches on `settings.<thing>_provider` and a `ValueError` listing allowed values, like `shared/task_queue/factory.py`. Add the `<thing>_provider` field (default = the fake) and any credentials to `shared/config.py` and `.env.example`.
5. **Wire and document.** Callers receive the provider from the factory at startup (`main.py`/`run_worker` factory), never instantiate a vendor class. Add the row to `docs/CONTRACTS.md` "Shared interfaces" and `docs/REFERENCE.md` §2 swappable systems.
6. **Test**: a contract test run against the fake (and the real one only in `tests/integration/` behind a reachability `skipif`), a factory test for each setting value and the bad value, and the caller's behaviour on `UnavailableError`. Run § Verify quick.

Reply with the interface methods, implementations, settings keys and verify results.
