# Prompts — spec 13 · Retention deletes stored objects

Spec: `docs/features/001-architecture-revamp/specs/13-retention-object-cleanup.md` · Wave 2
Worktree: `.claude/worktrees/001-architecture-revamp-13` · Branch: `feat/001-architecture-revamp-13`

## Parallel
- Runs in parallel with: 09, 10, 11, 12 (wave 2; no shared source files).
- Must be merged into BASE first: none.
- Merge order: any order within the wave.
- Never parallel with specs of another wave: a wave starts after the previous wave is merged into BASE.
- No dependency; may start any time (placed in wave 2 for load). Must not edit `scheduler/jobs/registry.py` (spec 09 owns it).

## Full pipeline (hand this to the agent)
```
Build spec 13 of feature 001-architecture-revamp end to end: run /feature-worktree 001-architecture-revamp 13, /feature-tdd 001-architecture-revamp 13, /feature-execute 001-architecture-revamp 13 and /feature-review 001-architecture-revamp 13 in that order, skipping any stage whose output already passes and stopping on any red stage; use the BASE branch named in docs/features/001-architecture-revamp/decisions.md; only when reviews/13-review.md ends Ready: yes, commit the worktree on feat/001-architecture-revamp-13, merge it --no-ff into BASE (on conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py or .env.example keep both sides), rerun the quick verify on the merged branch, log the merge sha in progress.md, and report one line: 13 · rows green/total · findings open · Ready · merge sha. Never push, never merge when Ready is no.
```

## One prompt per stage
- Worktree: `/feature-worktree 001-architecture-revamp 13`
- Red tests: `/feature-tdd 001-architecture-revamp 13`
- Execute: `/feature-execute 001-architecture-revamp 13`
- Review: `/feature-review 001-architecture-revamp 13`
- Merge:
  ```
  Spec 13 of 001-architecture-revamp has Ready: yes in docs/features/001-architecture-revamp/reviews/13-review.md: commit the worktree on feat/001-architecture-revamp-13, merge it --no-ff into the BASE branch from decisions.md, resolve conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py and .env.example by keeping both sides, rerun the quick verify on the merged branch, append the merge sha to progress.md; never push.
  ```
