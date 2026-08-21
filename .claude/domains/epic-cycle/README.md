---
kind: domain
domain: epic-cycle
status: active
goal: Land one project-board epic at a time — every child issue implemented, PR'd into dev, merged in order, and closed — so the epic closes only when dev actually holds all of it.
cadence: manual (one run per epic; kicked off by naming the epic)
---

# epic-cycle — one epic in, one epic done

Takes a single epic off [project 12](https://github.com/users/ledgercross-team/projects/12/views/1)
and works its sub-issues in blocked-by order under the `CONTRIBUTING.md` protocol: read the
issue whole, implement only its scope, run its Verify checks for real, open one PR into `dev`
per issue with the evidence in the body. Consumes the board + the issue briefs; produces
branches, stacked PRs, merged commits on `dev`, closed issues, and a `LOG.md` line per epic.
Anything the pipeline can't do for itself lands in [[dev-to-main-manual-gates]] instead of
being silently skipped.

## Current focus
**Idle.** G7 closed [#102](https://github.com/ledgercross-team/veritas-serverless/issues/102) with all
four children in `dev`. Next epic is Siam's call. What is unblocked right now:

- **#80 G10.3 White-label theming** — unblocked *by* this run: #63 was its blocker, and it is the
  first consumer of the `white_label` flag `billing.require_feature` now enforces. The natural
  follow-on.
- **#89–#93 (G12)** — five `continuous`, `parallel-safe` security and observability items, none blocked.
- **#85 G11.1, #88 G11.4, #75 G9.2, #68 G8.4, #153 G9.5, #149, #154** — unblocked, various lanes.

#154 (macOS build capacity) and #153 (SendGrid secret) are provisioning, not code; they belong with
the [[dev-to-main-manual-gates]] list rather than in a build cycle.

## Backlog
- [x] **G7 done** — #61/[#208](https://github.com/ledgercross-team/veritas-serverless/pull/208),
  #62/[#209](https://github.com/ledgercross-team/veritas-serverless/pull/209),
  #63/[#210](https://github.com/ledgercross-team/veritas-serverless/pull/210),
  #64/[#212](https://github.com/ledgercross-team/veritas-serverless/pull/212). Epic #102 closed.
- [ ] Hand [[dev-to-main-manual-gates]] (now four) to whoever runs the next `dev → main`. Gate 4 is
  the sharpest: every pre-G7.1 tenant is `starter`, so 500/month now binds them, and a live tenant
  above that 429s on the first revision.
- [ ] Pick the next epic or issue. #80 is the direct follow-on from G7.3.
- [ ] `e2e/run.sh` runs green locally against `dev-local` every cycle; the compose/container path
  still has not run since G6 and needs crabbox (`bash cbx.sh up demo && bash cbx.sh e2e demo`)

## Rules this loop runs by
- `CONTRIBUTING.md` is the protocol; `CLAUDE.md` + `DEVIATIONS.md` are read first, every run.
- One PR per issue, into `dev`, never `main`. The loop does not merge on its own say-so.
- Stacked PRs merge bottom-up per [[stacked-pr-merge-protocol]] — no `--delete-branch` mid-stack.
- A blocked issue gets a comment saying exactly what's missing, and the loop stops there.
  Frontend issues with a mocks-first checkbox stop for Siam's pick; they are not guessed at.

## Evidence & analysis
[[stacked-pr-merge-protocol]] · [[dev-to-main-manual-gates]]

## Metrics
None yet. If this ever needs numbers, the honest one is *issues merged per epic without a
repair pass* — the G6 run scored 8/8 merged but 0/8 clean, the G7 run 4/4 clean.

## Timeline
2026-08-21 | test run — loop created; substrate under `.claude/`. G6 retro filed as two docs. Started G7 at #61.
2026-08-21 | G7 #61 #62 #63 — merged one at a time into `dev` (#208, #209, #210), each green on CI before the next branched. No stack, so nothing to break: [[stacked-pr-merge-protocol]] held by being unnecessary. Turned up a fourth deploy gate, filed in [[dev-to-main-manual-gates]].
2026-08-21 | G7 #64 — three mocks published, stopped for a pick. Not implemented.
2026-08-21 | G7 #64 — B picked, built and merged (#212). Epic #102 closed. `check.sh` and `e2e/run.sh` both green on merged `dev`. Four PRs, four clean merges into `dev`, no repair pass.
