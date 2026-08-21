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
**G7 Billing and metering** ([#102](https://github.com/ledgercross-team/veritas-serverless/issues/102)) —
4 children, strictly sequential: #61 → (#62, #63) → #64.

## Backlog
- [ ] #61 G7.1 Stripe customer + plan model per tenant — unblocked (#25 closed)
- [ ] #62 G7.2 Metered usage reporting — blocked by #61
- [ ] #63 G7.3 Plan gates + enforcement — blocked by #61
- [ ] #64 G7.4 Dashboard billing page — blocked by #62; **needs Siam's pick on mocks before any implementation** (house rule + the issue's own Verify checkbox)
- [ ] Close #102 once all four are merged into `dev`
- [ ] Carry the three open gates in [[dev-to-main-manual-gates]] to whoever runs the next `dev → main`
- [ ] `e2e/run.sh` has not run since G6 merged — needs crabbox (`bash cbx.sh up demo && bash cbx.sh e2e demo`)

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
repair pass* — the G6 run scored 8/8 merged but 0/8 clean.

## Timeline
2026-08-21 | test run — loop created; substrate under `.claude/`. G6 retro filed as two docs. Started G7 at #61.
