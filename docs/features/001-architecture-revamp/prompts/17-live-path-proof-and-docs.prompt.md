# Prompts — spec 17 · Live-path proof and docs

Spec: `docs/features/001-architecture-revamp/specs/17-live-path-proof-and-docs.md` · Wave 3
Worktree: `.claude/worktrees/001-architecture-revamp-17` · Branch: `feat/001-architecture-revamp-17`

## Parallel
- Runs in parallel with: 14, 15, 16 (wave 3; no shared source files).
- Must be merged into BASE first: 01, 02, 03, 04, 05, 06, 07, 08, 09, 10, 11, 12, 13.
- Merge order: last in wave 3 (after 14, 15, 16).
- Never parallel with specs of another wave: a wave starts after the previous wave is merged into BASE.
- **Merges LAST in wave 3**, after 14, 15 and 16. After rebasing onto them, confirm its doc/HTML rows for 14-16 match what merged.

## Full pipeline (hand this to the agent)
```
Build spec 17 of feature 001-architecture-revamp end to end: run /feature-worktree 001-architecture-revamp 17, /feature-tdd 001-architecture-revamp 17, /feature-execute 001-architecture-revamp 17 and /feature-review 001-architecture-revamp 17 in that order, skipping any stage whose output already passes and stopping on any red stage; first confirm spec(s) 01, 02, 03, 04, 05, 06, 07, 08, 09, 10, 11, 12, 13 are merged into the BASE branch named in docs/features/001-architecture-revamp/decisions.md (stop if not); only when reviews/17-review.md ends Ready: yes, commit the worktree on feat/001-architecture-revamp-17, merge it --no-ff into BASE (on conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py or .env.example keep both sides), rerun the quick verify on the merged branch, log the merge sha in progress.md, and report one line: 17 · rows green/total · findings open · Ready · merge sha. Never push, never merge when Ready is no.
```

## One prompt per stage
- Worktree: `/feature-worktree 001-architecture-revamp 17`
- Red tests: `/feature-tdd 001-architecture-revamp 17`
- Execute: `/feature-execute 001-architecture-revamp 17`
- Review: `/feature-review 001-architecture-revamp 17`
- Merge:
  ```
  Spec 17 of 001-architecture-revamp has Ready: yes in docs/features/001-architecture-revamp/reviews/17-review.md: commit the worktree on feat/001-architecture-revamp-17, merge it --no-ff into the BASE branch from decisions.md, resolve conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py and .env.example by keeping both sides, rerun the quick verify on the merged branch, append the merge sha to progress.md; never push.
  ```
