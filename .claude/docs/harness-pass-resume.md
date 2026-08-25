---
kind: doc
domain: epic-cycle
title: Per-service harness pass — where it stopped
date: 2026-08-25
---

# Resume note

Branch `feat/per-service-harness`. **60 files staged, nothing committed.**
Review the diff before committing — several changes are behaviour-affecting.

## Where it stopped

`bash cbx.sh gate demo` was mid-run and had passed, in order:

    venv · up · quick · contract · tf · test · sql · face

Remaining, unverified this run: `e2e · rn · ios · android`, then the five spec
projects `journey · journey-blur · journey-selfie · web-sdk · dashboard`.

**Next command:** `bash cbx.sh gate demo` (it boots `up` + `quick` itself).
If the box has a stale stack: `bash cbx.sh down demo` first.

## Verified on the box this pass

- `cbx.sh ios` — the iOS SDK now drives the **real `/j`** on Linux (20 tests,
  2 skipped, was 3). Container runs `--network host` with `VERITAS_IOS_API_URL`.
- `cbx.sh android` — new `LiveJourneyTest` drives the real `/j` from the JVM,
  the Android twin of the iOS one. It caught three real contract mismatches
  before it went green, so it is not a test that cannot fail.
- `cbx.sh rn` — the RN bridge's 974 lines of Kotlin now compile
  (`settings.gradle` + `gradle.properties` + jvmTarget 17). Compiled by nothing
  before this.
- `cbx.sh face` — `/liveness-match` is gated for the first time: MiniFASNet
  scores, and it refuses a pasted-photo selfie.
- `cbx.sh quick` / `up` — both were **hanging forever** (bare `setsid` left the
  daemon a child of the script, so ssh never returned). Fixed with
  `setsid --fork`; this is what blocked `gate` at step two.

## Not done / open

1. **The gate has not completed end to end.** That is the one thing left.
2. **`docs/` (the public HTML spec suite) was not touched.** At least three
   pages are now stale: `docs/index.html:207` and `:872` (the analytics cron
   job — it did not exist, now exists and is hourly), and `docs/api.html`'s
   sandbox-fixture table, which omits `challenge` even though `pipeline.py`
   implements it and two tests now depend on it. CLAUDE.md says `docs/` is the
   source of truth and must move in the same PR.
3. **`e2e/api-contract.sh` will surface new findings** — `/v1/credentials/*` is
   now published in the OpenAPI document, so schemathesis can finally see it.
4. **`scripts/promote.sh` is still entirely unexercised.** `--to-latest=$pct`
   was never a valid gcloud flag, so the 10→50→100 promotion has never once
   run. Fixed, but trust nothing there until the dev/prod split is wired.
5. **`spa-server.py` binds `0.0.0.0`.** Same as the `http.server` it replaced,
   and the box firewalls those ports (checked), so it is not exposed — but
   CLAUDE.md says never bind public ports, so it should become `127.0.0.1`.

## Product bugs found and deliberately NOT changed

Each changes something a tenant or applicant sees, so they are decisions, not
edits:

- `services/api/app/routers/v1.py:126` — `cancel_existing` crosses the
  sandbox/live boundary: `list_sessions(..., live=None)` means a **test**-key
  create with a matching reference cancels a **live** session. One-line fix
  (`live=key["live"]`), but it changes tenant-visible behaviour.
- `services/api/app/routers/v1.py:436` — `POST /v1/sessions/{id}/cancel`
  returns an unhandled **500** for a session in `review` or `deciding`
  (no CANCELED edge in `state.ALLOWED`). The fix is genuinely ambiguous: add
  the edge (an operator's session can be cancelled under them) or return 409
  (a tenant-visible status change).
- `services/face` — passive PAD **was dead in production**: a single frame was
  handed to an adapter that required two, so MiniFASNet returned `None` on
  every call and `liveness` was really RetinaFace detection confidence, which a
  printed photo maxes out. This one WAS fixed, and it changes real applicant
  liveness verdicts — land it deliberately.

## Things learned that cost real runs

- `fixtures/realistic/selfies/*.jpg` are unusable for face work: the head fills
  the frame and SCRFD misses a face that large. Measured against the container:
  0 detections at 100% of frame, 0.88–0.90 once padded to 67%. Use
  `e2e/fixtures/make-selfie-frames.py`.
- The **accept** side of liveness has no gate anywhere and cannot get one from
  these fixtures — every face here is GAN-generated and flat, and PAD is right
  to refuse all of them. A genuine live capture is the only thing that would.
- `"challenge"` in a session reference is load-bearing: it is the sandbox
  fixture selector (`pipeline.py`) that makes `/j/face` issue a turn prompt.

## Still hardware, not harness

iOS past the Linux half (Xcode/Simulator/device → @nasifsafwan), Android
instrumented tests and the RN Maestro flow (both need an emulator or a phone;
the box has no `/dev/kvm`). `sdks/scripts/rn-e2e.sh` is new — it gives the RN
device e2e a runnable entry point for the first time.
