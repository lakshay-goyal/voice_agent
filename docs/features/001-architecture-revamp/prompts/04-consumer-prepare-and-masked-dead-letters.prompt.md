# Prompts — spec 04 · Consumer prepare step and masked dead letters

Spec: `docs/features/001-architecture-revamp/specs/04-consumer-prepare-and-masked-dead-letters.md` · Wave 1
Worktree: `.claude/worktrees/001-architecture-revamp-04` · Branch: `feat/001-architecture-revamp-04`

## Parallel
- Runs in parallel with: 01, 02, 03, 05, 06, 07, 08 (wave 1; no shared source files).
- Must be merged into BASE first: none.
- Merge order: any order within the wave.
- Never parallel with specs of another wave: a wave starts after the previous wave is merged into BASE.

## Full pipeline (hand this to the agent)
```
Build spec 04 of feature 001-architecture-revamp end to end: run /feature-worktree 001-architecture-revamp 04, /feature-tdd 001-architecture-revamp 04, /feature-execute 001-architecture-revamp 04 and /feature-review 001-architecture-revamp 04 in that order, skipping any stage whose output already passes and stopping on any red stage; use the BASE branch named in docs/features/001-architecture-revamp/decisions.md; only when reviews/04-review.md ends Ready: yes, commit the worktree on feat/001-architecture-revamp-04, merge it --no-ff into BASE (on conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py or .env.example keep both sides), rerun the quick verify on the merged branch, log the merge sha in progress.md, and report one line: 04 · rows green/total · findings open · Ready · merge sha. Never push, never merge when Ready is no.
```

## One prompt per stage
- Worktree: `/feature-worktree 001-architecture-revamp 04`
- Red tests: `/feature-tdd 001-architecture-revamp 04`
- Execute: `/feature-execute 001-architecture-revamp 04`
- Review: `/feature-review 001-architecture-revamp 04`
- Merge:
  ```
  Spec 04 of 001-architecture-revamp has Ready: yes in docs/features/001-architecture-revamp/reviews/04-review.md: commit the worktree on feat/001-architecture-revamp-04, merge it --no-ff into the BASE branch from decisions.md, resolve conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py and .env.example by keeping both sides, rerun the quick verify on the merged branch, append the merge sha to progress.md; never push.
  ```
