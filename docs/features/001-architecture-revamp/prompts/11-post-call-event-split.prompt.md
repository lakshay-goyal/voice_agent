# Prompts — spec 11 · Post-call event split

Spec: `docs/features/001-architecture-revamp/specs/11-post-call-event-split.md` · Wave 2
Worktree: `.claude/worktrees/001-architecture-revamp-11` · Branch: `feat/001-architecture-revamp-11`

## Parallel
- Runs in parallel with: 09, 10, 12, 13 (wave 2; no shared source files).
- Must be merged into BASE first: 04, 06.
- Merge order: any order within the wave.
- Never parallel with specs of another wave: a wave starts after the previous wave is merged into BASE.
- Specs 14 and 15 build on this post-call rewrite; they start only after 11 is merged.

## Full pipeline (hand this to the agent)
```
Build spec 11 of feature 001-architecture-revamp end to end: run /feature-worktree 001-architecture-revamp 11, /feature-tdd 001-architecture-revamp 11, /feature-execute 001-architecture-revamp 11 and /feature-review 001-architecture-revamp 11 in that order, skipping any stage whose output already passes and stopping on any red stage; first confirm spec(s) 04, 06 are merged into the BASE branch named in docs/features/001-architecture-revamp/decisions.md (stop if not); only when reviews/11-review.md ends Ready: yes, commit the worktree on feat/001-architecture-revamp-11, merge it --no-ff into BASE (on conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py or .env.example keep both sides), rerun the quick verify on the merged branch, log the merge sha in progress.md, and report one line: 11 · rows green/total · findings open · Ready · merge sha. Never push, never merge when Ready is no.
```

## One prompt per stage
- Worktree: `/feature-worktree 001-architecture-revamp 11`
- Red tests: `/feature-tdd 001-architecture-revamp 11`
- Execute: `/feature-execute 001-architecture-revamp 11`
- Review: `/feature-review 001-architecture-revamp 11`
- Merge:
  ```
  Spec 11 of 001-architecture-revamp has Ready: yes in docs/features/001-architecture-revamp/reviews/11-review.md: commit the worktree on feat/001-architecture-revamp-11, merge it --no-ff into the BASE branch from decisions.md, resolve conflicts in docs/CONTRACTS.md, shared/config.py, shared/events/event_types.py and .env.example by keeping both sides, rerun the quick verify on the merged branch, append the merge sha to progress.md; never push.
  ```
