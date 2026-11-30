# Prompts — setup and waves · 001-architecture-revamp

Per-spec prompts: `prompts/NN-<task>.prompt.md`. Run setup once, then wave by wave.

## Setup (once, before any spec)
```
Commit docs/features/001-architecture-revamp on feat/workflow-alignment, create branch integrate/001-architecture-revamp from it, and append "BASE: integrate/001-architecture-revamp" to docs/features/001-architecture-revamp/decisions.md (commit that too); no push.
```
Why: worktrees start from committed code (specs must exist inside them), and the feature skills forbid merging into the original base branch, so merges land on an integration branch.

## Wave prompt (replace W and the spec list)
```
Build wave W of 001-architecture-revamp: for each spec in the wave run the full pipeline in docs/features/001-architecture-revamp/prompts/NN-*.prompt.md in parallel, one general-purpose agent per spec, at most 3 agents at a time; merge each spec as soon as it is Ready in any order, except spec 17 which merges last; when the whole wave is merged, run the full verify plus docker compose up -d --build, docker compose ps and scripts/demo_call.py in the main checkout, then report one line per spec.
```

## What runs in parallel
| Wave | Specs (parallel) | Needs merged first | Merge order |
|---|---|---|---|
| 1 | 01, 02, 03, 04, 05, 06, 07, 08 | nothing | any |
| 2 | 09, 10, 11, 12, 13 | 09←04 · 10←05 · 11←04,06 · 12←06 · 13←none | any |
| 3 | 14, 15, 16, 17 | 14←07,11 · 15←05,11 · 16←10 · 17←01-13 | 14, 15, 16 any; 17 last |

## Never in parallel
- Specs from different waves (each wave's worktrees are cut from BASE after the previous wave merged).
- 10 and 16 (same `call_dispatcher/reconciliation.py`).
- 11 before 14 / 15 (they build on its post-call rewrite).
- `docker compose` from a worktree: live checks run only in the main checkout after each wave merges.

## Optional early start
A spec may start once its own "needs merged first" specs are in BASE (e.g. 13 any time, 12 after 06, 09 after 04, 10 after 05). Safe because file ownership is disjoint inside a wave; the cost is tracking dependencies by hand.
