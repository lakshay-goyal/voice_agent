# Prompts — spec 08 · Agent config providers and simulator shape

Spec: `docs/features/001-architecture-revamp/specs/08-agent-config-providers.md` · Wave 1
Worktree: `.claude/worktrees/001-architecture-revamp-08` · Branch: `feat/001-architecture-revamp-08`

## Parallel
- Runs in parallel with: 01, 02, 03, 04, 05, 06, 07 (wave 1; no shared source files).
- Must be merged into BASE first: none.
- Merge order: any order within the wave.
- Never parallel with specs of another wave: a wave starts after the previous wave is merged into BASE.

## Full pipeline (hand this to the agent)
```
Build spec 08 of feature 001-architecture-revamp end to end: run /feature-worktree 001-architecture-revamp 08, /feature-tdd 001-architecture-revamp 08, /feature-execute 001-architecture-revamp 08 and /feature-review 001-architecture-revamp 08 in that order, skipping any stage whose output already passes and stopping on any red stage; use the BASE branch named in docs/features/001-architecture-revamp/decisions.md; only when reviews/08-review.md ends Ready: yes, commit the worktree on feat/001-architecture-revamp-08, merge it --no-ff into BASE (on conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py or .env.example keep both sides), rerun the quick verify on the merged branch, log the merge sha in progress.md, and report one line: 08 · rows green/total · findings open · Ready · merge sha. Never push, never merge when Ready is no.
```

## One prompt per stage
- Worktree: `/feature-worktree 001-architecture-revamp 08`
- Red tests: `/feature-tdd 001-architecture-revamp 08`
- Execute: `/feature-execute 001-architecture-revamp 08`
- Review: `/feature-review 001-architecture-revamp 08`
- Merge:
  ```
  Spec 08 of 001-architecture-revamp has Ready: yes in docs/features/001-architecture-revamp/reviews/08-review.md: commit the worktree on feat/001-architecture-revamp-08, merge it --no-ff into the BASE branch from decisions.md, resolve conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py and .env.example by keeping both sides, rerun the quick verify on the merged branch, append the merge sha to progress.md; never push.
  ```
