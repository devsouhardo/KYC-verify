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
**Idle.** G7 closed at 5/5 — epic [#102](https://github.com/ledgercross-team/veritas-serverless/issues/102)
is closed and the milestone has no open issues. Next epic is Siam's call. What is unblocked right now:

- **#80 G10.3 White-label theming** — unblocked *by* this run: #63 was its blocker, and it is the
  first consumer of the `white_label` flag `billing.require_feature` now enforces. The natural
  follow-on.
- **#81 G10.4 Custom domains** — done outside this loop's own turn (like #85/#75 below): PR
  [#221](https://github.com/ledgercross-team/veritas-serverless/pull/221) open into `dev`, decision
  comment approved on the issue first. Not merged yet, and its live staging cert check needs an
  actual `terraform apply` this session couldn't make (no `terraform` binary, no GCP creds) —
  flagged on the PR for whoever runs it.
- **#89–#93 (G12)** — five `continuous`, `parallel-safe` security and observability items, none blocked.
- **#88 G11.4, #153 G9.5, #154 G8.10** — unblocked, various lanes.
- Closed while this entry was being written: **#85 G11.1** and **#75 G9.2**, both by Sou-hardo
  ([#217](https://github.com/ledgercross-team/veritas-serverless/pull/217),
  [#220](https://github.com/ledgercross-team/veritas-serverless/pull/220)) — the loop is not the only
  thing landing on `dev`, so this list is a snapshot, not a ledger. Also closed: **#149** by #152,
  verified on the container path over four accumulating gate runs, and **#215** by
  [#218](https://github.com/ledgercross-team/veritas-serverless/pull/218).
- **#68 G8.4 is blocked**, not unblocked as previously listed: its Verify gate is XCTest on an iOS
  simulator and no macOS toolchain exists in any environment we have. #154 is the blocker and now
  says so natively (`blocks #68`); #68 carries the `blocked` label. #69–#73 sit behind it.

#154 (macOS build capacity, now G8.10 under epic #103) and #153 (SendGrid secret, under epic #104)
are provisioning, not code — they belong with the [[dev-to-main-manual-gates]] list rather than in a
build cycle, but they are on the board under their epics so the milestones can't close around them.

## Backlog
- [x] **G7 done at 5/5** — the reopen is resolved: #215 (fast-pass sessions metered twice, so
  double-billed) merged as [#218](https://github.com/ledgercross-team/veritas-serverless/pull/218),
  stacked on [#216](https://github.com/ledgercross-team/veritas-serverless/pull/216) because it
  edited the same lines. Epic #102 closed again, this time with the goal actually true.
- [x] **G7 children** — #61/[#208](https://github.com/ledgercross-team/veritas-serverless/pull/208),
  #62/[#209](https://github.com/ledgercross-team/veritas-serverless/pull/209),
  #63/[#210](https://github.com/ledgercross-team/veritas-serverless/pull/210),
  #64/[#212](https://github.com/ledgercross-team/veritas-serverless/pull/212). All four in `dev`.
- [ ] Hand [[dev-to-main-manual-gates]] (now four) to whoever runs the next `dev → main`. Gate 4 is
  the sharpest: every pre-G7.1 tenant is `starter`, so 500/month now binds them, and a live tenant
  above that 429s on the first revision.
- [ ] Pick the next epic or issue. #80 is the direct follow-on from G7.3.
- [x] `e2e/run.sh` on the compose/container path — ran on crabbox during the #215 fix and PASSed,
  first time since G6. `bash cbx.sh up demo && bash cbx.sh e2e demo`, then `down` to free the box.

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
repair pass* — the G6 run scored 8/8 merged but 0/8 clean; the G7 run scored 4/4 clean at merge
and then needed a fifth, #215, so it is 5/5 merged with one repair pass. Worth keeping that
distinction: 4/4 clean was true and still missed a double-billing defect in G7.2 that no CI check
would ever have caught. "Clean at merge" measures the loop, not the code.

## Timeline
2026-08-21 | test run — loop created; substrate under `.claude/`. G6 retro filed as two docs. Started G7 at #61.
2026-08-21 | G7 #61 #62 #63 — merged one at a time into `dev` (#208, #209, #210), each green on CI before the next branched. No stack, so nothing to break: [[stacked-pr-merge-protocol]] held by being unnecessary. Turned up a fourth deploy gate, filed in [[dev-to-main-manual-gates]].
2026-08-21 | G7 #64 — three mocks published, stopped for a pick. Not implemented.
2026-08-21 | G7 #64 — B picked, built and merged (#212). Epic #102 closed. `check.sh` and `e2e/run.sh` both green on merged `dev`. Four PRs, four clean merges into `dev`, no repair pass.
2026-08-21 | Board hygiene, round 1 — no code — #153 attached to epic #104 (G9 5/5), #154 renamed G8.10 and attached to epic #103 (G8 10 children), G8 milestone + `group:G8`/`phase:4` applied, brief rewritten to house format. #154's existing `blocks #68` edge finished: #68 now labelled `blocked` and its Blocked-by line names #154 instead of the two already-merged issues.
2026-08-21 | Board hygiene, round 2 — [project 12](https://github.com/users/ledgercross-team/projects/12) was 190 rows, 88 of them merged/closed PRs auto-added by the "Pull request linked to issue" workflow. Archived all 88 (restorable from the project's Archived items) and added `-is:pr` to the six work views (All work / Board / Ready to start / Blocked / Siam / Sou-hardo) so future PRs never reclutter them; the workflow itself is still on and can only be turned off in the UI. Backfilled the two rows that had no milestone: #149 → G3 milestone + `phase:2` + `bug` (attached to epic #98, which stays closed — #149 was fixed and closed the same morning), #215 → G7 milestone, attached to epic #102, which **reopened**: G7's goal is not demonstrably true while a fast pass bills as both a verification and a fast pass, so the epic runs 4/5 until #215 lands. Every board row now carries milestone + lane + phase + group and sits under its epic.
2026-08-21 | G7 #215 — the reopen closed. Fast passes bumped both metered counters while `billing/metering.py` maps each to its own Stripe price, so a fast pass would have invoiced as a verification *and* a fast pass. Not the open pricing question the issue framed it as: `docs/credentials.html` already said "metered as `fast_pass_sessions` rather than folded into the general count", so the code had drifted from the spec and no `docs/` change was needed. Counters made disjoint at the one place they are written; `_over_cap` now reads their sum, which is what the dashboard already displayed. Stacked on #216 (same lines), merged bottom-up per [[stacked-pr-merge-protocol]] — audit clean, every merged PR reads `base=dev`. 500 tests, `tsc` clean, and the container-path e2e gate PASSed for the first time since G6. Epic #102 closed at 5/5; G7 milestone has no open issues but is itself still open.
2026-09-05 | Milestone sweep G0–G12 — 11 issues landed on `dev` (#232 #223 #233 #228 #251 #89 #91 #92 #93 + the two /v1 5xx), 2 closed as already-done (#249 #252), 6 blocked in writing (#153 #222 #259 #260 and the hardware halves of #71/#72/#73), 6 mitigation/review issues filed (#273–#278). Others' PRs: #265 merged, #257 repaired and re-run. Still open and codeable: #88 i18n, #229 classifier second feature, #231 paste recall, #254 publish workflow, #90 (PR up), #87 (blocked on wave 2 fixtures). See LOG.md 2026-09-05.
2026-09-06 | G12.4 mitigations #276 #273 #275 #274 and G11.4 #88 landed and closed after the merged-dev box gate (PRs #285–#288, #290); G2.7 #231 open as #289. CI billing-blocked all day; every gate ran on crabbox. See LOG.md 2026-09-06.
2026-09-06 | G2.7 #231 closed (#289, box gate on dev). G11.3 #87 landed as five stacked PRs (#291 non-government classes + validators + trust cap; #292–#295 twenty countries) and closed after the box gate on merged `dev`. `blocked` on #87 was stale (#229 had merged). What is left open needs a Mac, an account, billing, production, or a device — see LOG.md 2026-09-06.
