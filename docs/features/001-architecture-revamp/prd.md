# PRD — Architecture revamp: every workflow step matches the target architecture

Source: `docs/architecture_insights.html` ("Voice Agent Workflow Map", reviewed 27 Nov 2026, branch
`feat/workflow-alignment`), which renders `docs/ARCHITECTURE_REVIEW.md` §8f (gaps), §2 (findings F1-F30),
§6 (known limitations) and §9 (structure audit S1-S18).

## Goal

The target architecture is the one the workflow map already draws: the "AI Commerce Agent Platform:
Event-driven HLD" diagram (three lanes: call initiation and live requests; capture every material event;
independent event subscribers) and the owner's 32-step call workflow (steps 1-28, E1-E11, A1-A17).

Today 23 of 32 steps match, 7 are "partial" (steps 5, 20, E10, A8, A9, A12 and the A7/A10 lock), each tied to an
open gap, and several review findings are only partly fixed. This revamp closes every open gap, every partly
fixed finding and every open structure-audit item, so that every step of the map reads "matches" (or "inside
Vapi" for the speech steps) and every external call runs outside a database transaction.

## Requirements

1. **Config-first inbound (G2, step 5).** On `assistant-request` the backend loads the tenant's agent config once
   (through the cache) BEFORE it registers the call; the call row's `agent_config_id` is the id of the exact config
   sent to Vapi, so the tool authorizer and the assistant never disagree. Order becomes 4 → 5 → 6 → 7.
2. **Hang-up without a report (G3, step E10).** A call that stays `ended` without an end-of-call report is finalized
   from the `call.ended` facts (duration = ended_at - started_at, outcome `completed`) by the Call Lifecycle Manager,
   not failed. A report that arrives after that finalization is accepted: saved, copied onto the call where fields are
   empty, and never billed twice.
3. **Forwarding calls reconciled (G4, step E10).** Calls stuck in `forwarding` are reconciled like `in_progress` calls.
4. **Provider status poll (F19).** Before the reconciler fails a silent call or times out a missing report, it asks
   the voice provider for the call's real status and acts on the answer; the simulator answers that question locally.
5. **Configurable model and voice providers (G5, S16).** The agent config stores the LLM provider and voice provider
   (defaults `openai` / `vapi`); `build_assistant` reads them instead of hard-coding. A manual real-Vapi test
   checklist covers steps 12-15 and 24.
6. **Notifications sent outside the transaction (G6, F24, step A12).** The notification module commits the
   `pending` row first, sends outside any transaction, and records the result in a second short transaction; a crash
   between send and record never sends twice for the same notification.
7. **One CRM provider (G7, step 20, A10).** One `CrmProvider` interface with read and write methods, a local fake and
   an HTTP adapter for the mock; an in-call tool reads the CRM contact; the post-call CRM update uses the same provider.
8. **LLM call analysis (G8, steps A8, A9).** An LLM-backed `CallAnalyzer` produces summary, intent and resolution,
   selected by configuration, falling back to the keyword analyzer on any LLM failure.
9. **Post-call I/O out of the row lock (G9, S7, steps A7, A10).** The `call.finalized` handler does database work only
   and emits follow-up events; artifact storage, CRM update and analysis each run in their own handler with their own
   short transaction, idempotent per call.
10. **Refuse insecure secrets (F3).** Outside the local environment, every service refuses to start while any secret
    still has a `change-me` default.
11. **Masked dead letters (F14).** `dead_letter_events.envelope` is stored with PII masked, by both the consumer
    and the outbox relay.
12. **Stuck-job attempt cap (F18).** Stuck call-job recovery stops resetting a job after a configured number of
    attempts and fails it with `call_job.failed`.
13. **Normalizer edge cases (F28).** Unknown call types are not mapped to outbound; the webhook dedupe key does not
    embed a raw provider timestamp.
14. **Simulator reads the fixed tool shape (S18).** `find_first_article` reads `result["articles"]` only.
15. **Retention deletes stored objects.** The retention job deletes the object-storage object together with its
    `call_artifacts` row.
16. **Per-tenant tool call ids.** `tool_invocations.provider_tool_call_id` is unique per tenant, not globally.
17. **Live-path proof.** The demo script and integration tests exercise the new paths (config-first inbound, missing
    report, forwarding reconcile, CRM read tool, two-phase notification), and the architecture review and workflow
    map show every step as matching.

## Constraints

- Follow `docs/CONTRACTS.md` golden rules, `docs/CODEBASE_GUIDE.md` and `.claude/CLAUDE.md`.
- Build in at most three waves; specs inside one wave are independent of each other and run in parallel git
  worktrees.
- Every external system keeps a local twin so `docker compose up` runs with no accounts.
