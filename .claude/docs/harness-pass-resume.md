---
kind: doc
domain: epic-cycle
title: Per-service harness pass — what shipped and what is still open
date: 2026-08-25
---

# Per-service harness pass

Branch `feat/per-service-harness` → PR #264 into `dev`. Committed and pushed.

## The gate, end to end

`bash cbx.sh gate demo` → **PASS**, every surface the box can reach:

    venv · up · quick · contract · tf · test · sql · face · e2e · rn · ios · android
    specs: journey · journey-blur · journey-selfie · web-sdk · dashboard

`e2e` runs all five legs under `E2E_REQUIRE_ALL=1`, so a skipped leg is a
failure rather than a line nobody reads.

The gate names four things it does **not** run, each with its reason, rather
than passing over them: iOS past the Linux half and the Android instrumented
suite (both hardware — macOS and `/dev/kvm`), `cbx.sh apk` (no extra coverage
over the compile `android` just did), and `cbx.sh api-contract` (red for a
pre-existing reason, below).

## What this pass closed

- **The RN bridge's Kotlin half** — 908 lines plus 66 of androidTest belonged to
  no Gradle build. It is normally compiled inside a generated RN host app that
  is never committed, so a syntax error shipped past everything. Standalone
  `settings.gradle`; `cbx.sh rn` builds it.
- **Both native SDKs now drive the real `/j`.** Every other SDK test is scored
  by a fake this repo also wrote, so a field or status rename in `services/api`
  broke the SDKs with all gates green. iOS's live test was fenced behind
  `#if os(iOS)` though nothing in its body needs iOS; Android's `LiveJourneyTest`
  is its twin. Neither needs a device.
- **`/liveness-match` is gated at all** — and it found that passive PAD was dead
  in production (see below).
- **The deploy path can turn a build red.** `migrate` and `smoke` had no
  `set -e`, so a failing migration or smoke test deployed green.
- **`cbx.sh quick`/`up` no longer hang forever.** `setsid(1)` only forks when it
  is already a process group leader, so the daemon stayed a child of the script
  and ssh never returned. This was blocking `gate` at step two.

## Still open

1. **`e2e/api-contract.sh` is red, and now has more to say.** `/v1/credentials/*`
   is published in the OpenAPI document for the first time, so schemathesis can
   finally generate cases for it. The pre-existing failure — the published
   schema under-declares its own 400/404 responses on operations documented as
   `200, 422` — is a real finding about the contract integrators build against.
   Read the failures; do not widen the checks to silence them.
2. **`scripts/promote.sh` is entirely unexercised.** `--to-latest=$pct` was never
   a valid gcloud flag (it is a boolean), so the 10→50→100 traffic shift aborted
   on its first iteration and has never once run. Fixed, but trust nothing there
   until the dev/prod split is actually wired.
3. **The accept side of liveness has no gate anywhere** and cannot get one from
   these fixtures — every face here is GAN-generated and flat, and PAD is right
   to refuse all of them. Only a genuine live capture would close it.

## Product bugs found and deliberately NOT changed

Each alters what a tenant or applicant sees, so they are decisions, not edits:

- `services/api/app/routers/v1.py:126` — `cancel_existing` crosses the
  sandbox/live boundary: `list_sessions(..., live=None)` means a **test**-key
  create with a matching reference cancels a **live** session. One-line fix
  (`live=key["live"]`), but it is tenant-visible.
- `services/api/app/routers/v1.py:436` — `POST /v1/sessions/{id}/cancel` returns
  an unhandled **500** for a session in `review` or `deciding` (no CANCELED edge
  in `state.ALLOWED`). The fix is genuinely ambiguous: add the edge (an
  operator's session can be cancelled out from under them) or return 409 (a
  tenant-visible status change).

One that **was** fixed, and needs landing deliberately because it changes real
applicant liveness verdicts: `services/face` handed `_pad.evaluate()` a single
frame while the adapter required two, so MiniFASNet returned `None` on every
call and `liveness` was really RetinaFace detection confidence — which a printed
photo maxes out. The response reported `pad: minifasnet` off `Path.is_file()`
the whole time.

## Things learned that cost real runs

- `fixtures/realistic/selfies/*.jpg` are unusable for face work: the head fills
  the frame and SCRFD misses a face that large relative to its input. Measured
  against the container — 0 detections at 100% of frame, 0.88–0.90 once padded
  to 67%. Use `e2e/fixtures/make-selfie-frames.py`, which letterboxes with real
  headroom the way a front camera does.
- `"challenge"` in a session reference is load-bearing: it is the sandbox
  fixture selector (`services/api/app/pipeline.py`) that makes the first
  `/j/face` answer with a turn prompt. Both SDK live-journey tests depend on it,
  and it is now in `docs/api.html` where integrators can find it.
- A backtick inside a double-quoted ssh payload runs on the **box**; `$PATH` in
  one expands on the **laptop**. Both shipped as bugs in `cbx.sh` this pass and
  neither is caught by `bash -n`.

## Still hardware, not harness

iOS past the Linux half (Xcode, Simulator, device → @nasifsafwan), the Android
instrumented suite, and the RN Maestro flow — the last two need an emulator or a
phone and the box has no `/dev/kvm`. `sdks/scripts/rn-e2e.sh` is new: it gives
the RN device e2e a runnable entry point for the first time, and fails closed on
every prerequisite instead of exiting 0.
