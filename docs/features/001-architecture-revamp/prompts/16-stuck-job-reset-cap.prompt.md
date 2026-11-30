# Prompts — spec 16 · Stuck-job reset cap

Spec: `docs/features/001-architecture-revamp/specs/16-stuck-job-reset-cap.md` · Wave 3
Worktree: `.claude/worktrees/001-architecture-revamp-16` · Branch: `feat/001-architecture-revamp-16`

## Parallel
- Runs in parallel with: 14, 15, 17 (wave 3; no shared source files).
- Must be merged into BASE first: 10.
- Merge order: any order among 14, 15, 16; always before 17.
- Never parallel with specs of another wave: a wave starts after the previous wave is merged into BASE.

## Full pipeline (hand this to the agent)
```
Build spec 16 of feature 001-architecture-revamp end to end: run /feature-worktree 001-architecture-revamp 16, /feature-tdd 001-architecture-revamp 16, /feature-execute 001-architecture-revamp 16 and /feature-review 001-architecture-revamp 16 in that order, skipping any stage whose output already passes and stopping on any red stage; first confirm spec(s) 10 are merged into the BASE branch named in docs/features/001-architecture-revamp/decisions.md (stop if not); only when reviews/16-review.md ends Ready: yes, commit the worktree on feat/001-architecture-revamp-16, merge it --no-ff into BASE (on conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py or .env.example keep both sides), rerun the quick verify on the merged branch, log the merge sha in progress.md, and report one line: 16 · rows green/total · findings open · Ready · merge sha. Never push, never merge when Ready is no.
```

## One prompt per stage
- Worktree: `/feature-worktree 001-architecture-revamp 16`
- Red tests: `/feature-tdd 001-architecture-revamp 16`
- Execute: `/feature-execute 001-architecture-revamp 16`
- Review: `/feature-review 001-architecture-revamp 16`
- Merge:
  ```
  Spec 16 of 001-architecture-revamp has Ready: yes in docs/features/001-architecture-revamp/reviews/16-review.md: commit the worktree on feat/001-architecture-revamp-16, merge it --no-ff into the BASE branch from decisions.md, resolve conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py and .env.example by keeping both sides, rerun the quick verify on the merged branch, append the merge sha to progress.md; never push.
  ```
