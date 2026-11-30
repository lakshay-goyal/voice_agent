# Prompts — spec 10 · Provider status poll

Spec: `docs/features/001-architecture-revamp/specs/10-provider-status-poll.md` · Wave 2
Worktree: `.claude/worktrees/001-architecture-revamp-10` · Branch: `feat/001-architecture-revamp-10`

## Parallel
- Runs in parallel with: 09, 11, 12, 13 (wave 2; no shared source files).
- Must be merged into BASE first: 05.
- Merge order: any order within the wave.
- Never parallel with specs of another wave: a wave starts after the previous wave is merged into BASE.
- Spec 16 edits the same `call_dispatcher/reconciliation.py`; 16 starts only after 10 is merged.

## Full pipeline (hand this to the agent)
```
Build spec 10 of feature 001-architecture-revamp end to end: run /feature-worktree 001-architecture-revamp 10, /feature-tdd 001-architecture-revamp 10, /feature-execute 001-architecture-revamp 10 and /feature-review 001-architecture-revamp 10 in that order, skipping any stage whose output already passes and stopping on any red stage; first confirm spec(s) 05 are merged into the BASE branch named in docs/features/001-architecture-revamp/decisions.md (stop if not); only when reviews/10-review.md ends Ready: yes, commit the worktree on feat/001-architecture-revamp-10, merge it --no-ff into BASE (on conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py or .env.example keep both sides), rerun the quick verify on the merged branch, log the merge sha in progress.md, and report one line: 10 · rows green/total · findings open · Ready · merge sha. Never push, never merge when Ready is no.
```

## One prompt per stage
- Worktree: `/feature-worktree 001-architecture-revamp 10`
- Red tests: `/feature-tdd 001-architecture-revamp 10`
- Execute: `/feature-execute 001-architecture-revamp 10`
- Review: `/feature-review 001-architecture-revamp 10`
- Merge:
  ```
  Spec 10 of 001-architecture-revamp has Ready: yes in docs/features/001-architecture-revamp/reviews/10-review.md: commit the worktree on feat/001-architecture-revamp-10, merge it --no-ff into the BASE branch from decisions.md, resolve conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py and .env.example by keeping both sides, rerun the quick verify on the merged branch, append the merge sha to progress.md; never push.
  ```
