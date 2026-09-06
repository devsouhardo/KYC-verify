---
kind: doc
domain: epic-cycle
title: Milestone sweep 2026-09-05 — what landed, what is blocked, what is left
date: 2026-09-05
status: adopted
links: [[harness-pass-resume]]
---

# Milestone sweep, 2026-09-05

Owner's ask: pull, start at G0, finish everything unfinished, others' work
included, no 5xx, skip anything needing a Mac; merge each PR into `dev` when
green; keep the integration coverage and the harness skills true.

Every open issue from G0 to G12 read and either landed, blocked in writing, or
left for hardware. Landed on `dev`, one PR each, verified on the box before
merge: G1.7 retake copy (#232 → #266), G10 theme dropped by SQLStore (#223 →
#267, migration 0019 + a round-trip of every customer field), G10.8 roster
picker readable by reviewers (#233 → #268, new `GET /d/team/assignable`, browser
spec walks the reviewer path via `?role=`), G11.5 + #251 registry-driven picker
and level editor (#269, `document_options` on the bootstrap, `GET /d/documents`,
no per-document code left in `frontend/src`), G12.1 scanning (#271: pip-audit /
npm audit / trivy on every PR, weekly ZAP + face image, proven to bite by a
red draft), G12.3 monitoring (#272: five new alerts, thirteen runbooks, a
checker in the infra gate), G12.4 + G12.5 (#279: threat model with #273–#277
filed, SOC2/ISO control map with #278 as the first quarterly walk). The two
`/v1` bugs the harness pass recorded as "found and deliberately unchanged" are
changed now on the owner's ask for no 5xx: cancel from review is legal, cancel
while deciding is a 409, `cancel_existing` stays on its own side of the
sandbox/live line, and `limit=0` no longer indexes an empty page (#280 — that
last one found by the contract leg once it actually ran).

Others' work landed too: #265 (Nasif's device-script fixes; its checks had
failed ten days ago only because Actions billing was failing that day) and the
device-rig PR #257 got the two fixes its first remote run needed — the Maestro
installer now redirects (`curl -L`) and the Ubuntu runner has to free disk
before an emulator boots.

Blocked, and said so on the issue: #153 (no SendGrid key anywhere an agent can
reach), #222 (live apply + DNS on a real domain), #259/#260 (registry
credentials, GitHub plan), the hardware halves of #71/#72/#73. #249 and #252
were already done by merged PRs and closed by hand — `Closes` only fires on
merges into `main`, so every issue closed today was closed by hand.

Harness: the contract leg had never run on the box (no schemathesis in a venv
older than setup.sh), `/v1` now declares its error responses so that leg
stops flagging documented codes, `cbx.sh security` and `cbx.sh load` exist,
and `gate` runs security. The first 100-*journeys*/s soak buried the shared
box; the rate is requests now and VUs are capped.
Refs: PRs #266–#272, #279, #280; issues #273–#278.


## 2026-09-06 follow-up

Landed and closed on `dev`, each after the box gate on the merged tree:
#276, #273, #275, #274 (the G12.4 mitigations, PRs #285–#288) and **#88
G11.4 journey i18n** (#290: bn/ar/es/fr/id/vi packs, header switcher, RTL
for ar, Noto Sans Arabic/Bengali bundled as fallback faces, `i18n` spec in
the gate). **#231** is open as PR #289 (run-level seam gate, 9/40 → 15/40
at 0/60 FP) — merge it, run `up`+`test` on `dev`, then close. Nasif's #257
still waits on Actions billing. Two things learned: a mid-flow refresh
lands on a route and never re-runs the bootstrap, so anything the
bootstrap sets (locale) must also be restored at boot; and the box's
Chromium has no Arabic/Bangla fonts, so screenshots of those scripts need
the faces bundled with the app.

## Still open and codeable, in the order to take them

1. **#88 G11.4 journey i18n** — ~150 hardcoded journey strings, six locale
   packs (bn, ar, es, fr, id, vi), RTL audit for ar. Mechanical and large.
2. **#229 G11.6 offline classifier second feature** — `classify.py` is already
   registry-hue-driven (the issue comment saying otherwise is stale); the
   second feature has to survive blur/glare/crop. Position-free hue-histogram
   peaks are the cheapest candidate; the honest fallback is scoring only the
   level's documents.
3. **#254 signed publish workflow** — the workflow can be written credential-
   free (dry-runs on PRs, tag-gated release jobs behind an environment);
   #259's credentials are the owner's.
4. **#231 paste-detection recall** — research; the `SPLICE_DETECTED` asymmetry
   is the lead.
5. **#87** — landed 2026-09-06 as #291–#295 (the fixtures were the generator, extended; the `blocked` label was stale). (#90 landed as #283, #229 as #282,
   #254's workflow as #281 — all after this doc was first written.)

## Two things worth not re-learning

- `Closes #N` in a PR into `dev` closes nothing; the default branch is `main`.
  Close by hand after the merge, with the PR number in the comment.
- A k6 `constant-arrival-rate` against a target that cannot keep up will
  climb to `maxVUs` and take a shared box with it. Cap VUs at a few seconds
  of arrivals and make `dropped_iterations` a threshold; the first soak here
  did not, and the crabbox owner process was killed under it.
