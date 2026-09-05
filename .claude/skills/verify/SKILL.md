# verify

Verify-before-ship loop for this repo. Run after building any feature, before
declaring done or opening a PR.

**Run the legs your diff touches, and only those.** Verifying an API change on
an iPhone is theatre; shipping a capture change without one is negligence.

| If the diff touches | Run |
|---|---|
| `services/api/`, `/v1`, `/j`, `/d` | Unit → Stack → **Journey** → Storage |
| `services/face/` | Unit → Stack (`up full`) → **Face** → Journey |
| `migrations/`, anything touching the schema | **SQL** → Unit → Stack → Journey |
| `frontend/` journey or capture | Unit → Stack → **Browser** (`journey` + `journey-blur` + `journey-selfie`) |
| `frontend/` dashboard | Unit → **Browser** (`dashboard`, needs quick mode) |
| `frontend/public/veritas.js`, `frontend/src/lib/journey.ts` (Web SDK) | Unit → Stack → **Browser** (`web-sdk`) + **Contract** |
| anything touching uploads, signed URLs, buckets, or `infra/terraform` CORS | **Storage** + **Browser** (`journey`) |
| `infra/terraform/` | **Infra** (fmt, validate, policy scan, and every alert policy links an existing runbook) |
| `security/`, `trivy-secret.yaml`, `.trivyignore.yaml`, a dependency pin or lockfile | **Security** |
| `docs/soc2-readiness.html` | **Security** (`check-controls.py` runs first) |
| `e2e/load/` | **Load** (a short profile; the full soak is manual) |
| `/v1` request or response shapes | **API contract** |
| `e2e/` itself — run.sh, a spec, playwright.config.ts, the fixtures | **Journey** + every **Browser** project the change touches |
| `sdks/android/` | **Android** |
| `sdks/ios/` | **iOS-linux** on the box, then **iOS** (Nasif) for anything Apple |
| `sdks/react-native/`, `sdks/README-contract.md`, `docs/integration.html` | **React Native** (which includes Contract) |
| `.github/workflows/`, `cloudbuild.yaml`, `Dockerfile`, `scripts/` | the legs the changed job runs, plus **Container** if it deploys |
| `cbx.sh`, root `setup.sh`, `.crabbox.yaml` — the harness itself | **bash cbx.sh gate `<name>`**, whole. The wrapper is where the strictness lives (`E2E_REQUIRE_ALL`, `REQUIRE_TRIVY`, `set -e`), so a bug here makes every other green meaningless |

Or, on the box, run the lot: `bash cbx.sh gate <name>`. It boots its own
prerequisites (`up` and `quick`), runs every surface the box can reach, and ends
by naming the four it does not run and why: the two hardware holes, plus `apk`
and `api-contract`.

A verifier sub-agent should run the legs fresh — the builder checking its own
work misses what a clean session catches.

## Unit

```sh
./scripts/check.sh          # api + face pytest, frontend tests + bundle guard
bash cbx.sh test <name>     # ...on the box
```

This is CI's `tests` job and nothing more. It does **not** run the migration
gate, the storage gate, the infra gate or any SDK job — those are the legs
below, and `check.sh`'s own header lists them. A PASS here is not "CI is green".
Add a focused test for the change if none covers it.

## Stack

```sh
scripts/dev-local.sh up          # quick: in-memory, no object store
scripts/dev-local.sh up full     # compose: Postgres + floci-gcp + the real face container
bash cbx.sh up <name>            # ...the same full stack, on the box
```

`up full` is required whenever the change touches face, rectify, storage, or
uploads — quick mode has no object store, so it cannot sign a URL and routes
uploads through `/j/upload-local` instead.

## Journey

```sh
API_URL=http://localhost:8000 TEST_KEY=vk_test_localdevlocaldevlocal000 \
  GUI_URL=http://localhost:8088 GCS_URL=http://localhost:4588 \
  FACE_URL=http://localhost:8100 E2E_REQUIRE_ALL=1 ./e2e/run.sh
bash cbx.sh e2e <name>           # ...on the box (sets all of the above)
```

API journeys + the no-browser door + storage + the face container + the GUI
screenshot walk. **Pass `E2E_REQUIRE_ALL=1` against a full stack**: without it a
leg whose prerequisite is missing prints `SKIPPED` and the run still ends in
PASS, which is how the browser walk and the report-signature check went
unrun for weeks. Against a deployed environment leave it off — face and the GUI
are genuinely unreachable there.

For UI changes, also screenshot the specific screen with the playwright CLI
**and look at it** — a valid PNG of an error screen passes every automated check.

## Storage

Part of `e2e/run.sh`, and worth running alone when the diff is upload-shaped:

```sh
API_URL=... TEST_KEY=... GUI_URL=http://localhost:8088 GCS_URL=http://localhost:4588 \
  ./e2e/storage-signed.sh
```

Asserts the applicant's real path: the API mints a V4 signed URL, the bucket
answers the browser's CORS preflight, the PUT is accepted, and the object lands
byte-identical. Runs against compose (floci-gcp) and against a deployed API on
real GCS unchanged; Cloud Build runs it after every deploy for that reason.

## SQL

```sh
./scripts/sql-gate.sh            # needs docker
bash cbx.sh sql <name>           # ...on the box
```

alembic `upgrade head` → `downgrade -1` → `upgrade head` against a throwaway
Postgres, then the 22 SQLStore integration tests. Those tests `skipif` on
`VERITAS_SQL_DSN`, so every run that does not set one — `scripts/check.sh`
included — passes them vacuously; this gate sets the DSN and fails if nothing
actually ran. The down-then-up matters: a downgrade that has fallen behind its
own upgrade only shows itself on the way back.

## Face

```sh
FACE_URL=http://localhost:8100 GCS_URL=http://localhost:4588 ./e2e/face-service.sh
bash cbx.sh face <name>          # ...on the box
```

The only gate that talks to `services/face`. Everything else passes with the
container stopped — `_doc_quality` and `_tamper_signals` swallow every
exception by design so a missed check never strands an applicant, and every
e2e session uses a `vk_test_` key, so `_face_run` answers from sandbox
templates and the container is never called. This asserts the quality gate
scores a sharp capture and a defocused one differently, that rectify writes its
object, that the portrait embeds (via the ghost cross-check), that every tamper
signal is present, and — the biometric half nothing else in the repo reaches —
that `/liveness-match` reports `pad: minifasnet`, meaning MiniFASNet actually
returned a score rather than the run falling back to detector confidence, and
that it **refuses a pasted-photo selfie**: score under the review floor, and no
rejected frame allowed to contribute a match.

Two things that cost real runs to learn, so they are worth not re-learning.
The selfie frames are generated by `e2e/fixtures/make-selfie-frames.py`, not
taken from `fixtures/realistic/selfies/`: those are 512x512 crops where the head
fills the frame, and SCRFD misses a face that large relative to its input —
measured, 0 detections at 100% of frame against 0.88-0.90 once padded to 67%.
And the **accept** side of liveness has no gate anywhere, because passing PAD
needs a genuine live capture of a real person; every face fixture here is
GAN-generated and flat, and PAD is correct to refuse all of them. The match
maths is covered instead by the ghost cross-check in the portrait step.

`/health` proves none of it — `model` echoes an env var and the detector loads
lazily, so a weightless image answers it identically; the one thing it reads off
disk is whether `pad.onnx` is baked.

Needs `up full` / `cbx.sh up` — quick mode has no face container.

## Browser

```sh
bash cbx.sh up <name>          # compose: everything but the dashboard project
bash cbx.sh spec <name> journey
bash cbx.sh spec <name> journey-blur
bash cbx.sh spec <name> journey-selfie
bash cbx.sh spec <name> web-sdk

bash cbx.sh quick <name>       # quick mode on :8001/:8089, for the dashboard
bash cbx.sh spec <name> dashboard
```

`journey` is the document capture gate: Chromium replays
`e2e/fixtures/camera/*.y4m` as the webcam, so `getUserMedia` → the on-device
quality gate → a V4-signed PUT all run for real, and the object is read back out
of the bucket. `journey-blur` is the same walk with a defocused feed that must
be **refused** on the review screen — without it the first proves nothing.

`journey-selfie` is the face step: the hold-still burst, the server's turn
prompt and the longer guided burst under it, every frame a signed PUT, plus the
camera-denied fallback. No liveness verdict there is real (sandbox key), which
is `face-service.sh`'s leg — what it gates is that frames leave the browser and
reach the bucket.

Traces and video land in `e2e/artifacts/playwright/` on failure. Note the
`journey` gate is on the review screen ("Use this photo"), not the shutter —
the shutter only waits on the camera being ready.


## Infra

```sh
bash cbx.sh tf <name>          # terraform fmt + validate + trivy config
./infra/check.sh --fix         # rewrite formatting instead of failing on it
```

Offline — `init -backend=false`, no credentials, no state. Reviewed policy
exceptions live in `infra/terraform/.trivyignore.yaml`, each with a reason and
an `expired_at` trivy actually enforces (the plain format's revisit date was a
comment nothing read).

## API contract

```sh
API_URL=http://localhost:8000 TEST_KEY=vk_test_localdevlocaldevlocal000 ./e2e/api-contract.sh
bash cbx.sh api-contract <name>  # ...on the box
```

Schemathesis generates cases from `/v1/openapi.json` — the same document
integrators build against — so it covers inputs nobody chose to write down.
Read-only operations by default; see the note in the script before widening it.
Installed into `.venv` by `scripts/setup.sh` (`e2e/requirements.txt`).

**What it found, and what changed.** The first run that actually executed on
the box (2026-09-05 — the venv there predated schemathesis, so every earlier
"run" was the "not installed" line) reported one real 5xx: `limit=0` indexed an
empty page. Fixed, with a test. Every `/v1` router now declares its error
responses (`app/openapi.py`, attached at the router), so documented `400`/`404`/
`409`s no longer read as "undocumented". The generator is throttled to
`--rate-limit 8/s`, under `RATE_SUSTAINED = 10.0` in
`services/api/app/middleware.py`, so `429`s are the product's answer to abuse
rather than the harness outrunning it. Still red for one reason, and it is
schemathesis's: `TRACE`/`Unsupported methods` findings against Starlette's
`405`, which carries an `Allow` header schemathesis considers invalid. Read the
findings; do not widen the checks to silence them. Stays out of `gate` until
that last one is understood.

## Security

```sh
./scripts/security-check.sh      # needs docker (trivy runs from its image)
bash cbx.sh security <name>      # ...on the box
```

CI's `security` job (G12.1), same commands and pins: `check-controls.py` over
the readiness table, `pip-audit --strict` over both services' pins, `npm audit`
at critical over the three lockfiles, `trivy fs` (vulnerabilities + secrets)
over the tree and `trivy image` over a freshly built API image. Suppressions
live in `security/` and `trivy-secret.yaml` with a reason and an expiry — an
empty file is the expected state, and a suppression is a finding until it has
both. The weekly workflow (`security-weekly.yml`) adds the ZAP baseline and the
face image; neither is repeated here.

## Load

```sh
RATE=20 DURATION=1m bash cbx.sh load <name>   # smoke the script: seconds
bash cbx.sh load <name>                        # 100 req/s × 10 min, the soak
```

k6 from its image against the box's **quick** API (in-memory, so this is the
API, the state machine and the store under load — not Gemini, not Cloud Run).
`RATE` is HTTP requests per second; a journey is six. Thresholds are
`docs/pipeline.html`'s budget verbatim, and `dropped_iterations` is a threshold
too: a target that cannot keep up fails, it does not get buried under VUs. The
CI `Load test` workflow is `workflow_dispatch` only and boots its own API;
pointing it anywhere real takes two explicit inputs and the script still refuses
a host that looks like one.

## Android

```sh
./sdks/scripts/android-e2e.sh                              # in-process fake /j/…
API_URL=http://10.0.2.2:8000 TEST_KEY=vk_test_localdevlocaldevlocal000 \
  GCS_URL=http://10.0.2.2:4588 ./sdks/scripts/android-e2e.sh   # against `up full`
./sdks/scripts/android-e2e.sh --testlab                    # real devices, billed
```

Needs an emulator or a plugged-in phone. **Not runnable on crabbox** — no
`/dev/kvm` there, so no AVD boots.

What the box does run, and what every Android diff should at minimum pass:

```sh
bash cbx.sh android <name>   # ./gradlew build  +  assembleDebugAndroidTest
```

The second half is not redundant: `build` builds only the androidTest *lint
model*, so until it was added the 628 lines of instrumented tests were compiled
by nothing and could rot into not compiling with every gate green. Compiling
them is not running them — that still needs a device.

`build` also runs `LiveJourneyTest`, which is not a compile check: the target
exports `VERITAS_ANDROID_API_URL`, so that one test drives consent → both
document sides → extract → confirm → the challenge burst → a decision against
compose's real `/j`, over HTTP. Every other test in the module is scored by
`FakeJourney`, which this repo also wrote — so it is the only Android test that
notices a field or status rename in `services/api`. Needs `up`. Its iOS twin is
in **iOS-linux** below.

The overlay tests leave the applicant-facing guides in `e2e/artifacts/android/`.
Look at them, and put them in the PR for UI changes.

## iOS-linux

```sh
bash cbx.sh ios <name>       # swift build + swift test in a Linux container, on the box
```

Run this first on any `sdks/ios/` diff — it is the half that does not need a
Mac, and it covers the ~1,650 of the package's 2,550 lines that compile on
Linux (`JourneyClient`, `OfflineUploadQueue`, the quality thresholds). 20 tests,
2 of which skip themselves because they need ImageIO.

The target runs the container on `--network host` with `VERITAS_IOS_API_URL`
set, so `testLivenessFlowAgainstDevLocalReachesDecision` runs against compose
rather than skipping: consent -> both document sides -> extract -> confirm ->
the challenge burst -> a decision, over real HTTP. That is the only test in the
package that speaks the deployed `/j` contract instead of the hand-written
`FakeJourneyServer`, which is what makes it the one that catches a field or
status rename. It needs `cbx.sh up` first.

It proves the package still builds and those tests still pass. It does **not**
prove the SDK works: every Apple framework is behind `#if canImport(…)`, so
Linux compiles AVFoundation capture, the UIKit/SwiftUI overlays and
BackgroundTasks straight out. A symbol that exists only on a Mac passes here.

## iOS

```sh
./sdks/scripts/ios-e2e.sh            # swift test + an iOS Simulator build/test
./sdks/scripts/ios-e2e.sh --device   # ...on a real iPhone
```

macOS only, so this is [@nasifsafwan](https://github.com/nasifsafwan)'s leg —
he has the only Mac and the only iPhone (setup in `CONTRIBUTING.md`). Paste the
run into the PR. This is what actually builds the capture path, and `--device`
is the only thing that touches a camera, because the Simulator has none.

The one test that drives a real `/j` is opt-in and silently skips otherwise:
set `VERITAS_IOS_API_URL=http://127.0.0.1:8000` with `scripts/dev-local.sh up`
running to include it. For `--device` that URL must be the Mac's LAN IP —
`127.0.0.1` on a phone is the phone. The script prints which mode it ran in;
read that line before believing the green.

## React Native

```sh
bash cbx.sh rn <name>        # TS build+test+typecheck, example:check, pack, contract, Kotlin bridge
```

Locally the same thing, from `sdks/react-native/`: `npm ci && npm run build &&
npm test && npm run example:typecheck && npm run example:check`, then `python3
sdks/scripts/check-rn-package.py` and `check-event-contract.py` from the repo
root. Run `npm run build` first — `npm test` runs against `lib/`, so a stale
build passes against code you did not change. `example:check` is the only thing
asserting `example/Sources/VeritasSDK` is still symlinks into `sdks/ios/`.

The bridge's Kotlin half is compiled now: `cbx.sh rn` and the `android` CI job
both point `sdks/android`'s wrapper at `../react-native/android`. The Swift half
still is not — see "Known holes".

All of that is compile-and-unit. The flow the bridge actually promises has its
own gate, and it needs a device:

```sh
VERITAS_SESSION_TOKEN=<sandbox token> ./sdks/scripts/rn-e2e.sh android
VERITAS_SESSION_TOKEN=<sandbox token> ./sdks/scripts/rn-e2e.sh ios   # macOS
```

It generates the example host, installs it, and drives
`example/.maestro/journey.yaml` — consent, both document sides, extraction,
confirmation, selfie liveness, decision — then asserts the JS event log carries
the Web SDK's event names and payload keys. That flow existed for weeks with no
script calling it. **Not runnable on crabbox**: Maestro needs an emulator or a
phone, and the box has no `/dev/kvm`. Keep `challenge` in the session
reference — it is the sandbox fixture selector that makes the selfie step issue
a turn prompt, which the flow asserts.

## Contract

```sh
python3 sdks/scripts/check-event-contract.py
bash cbx.sh contract <name>  # ...plus the RN package guard, on the box
```

Fails if the contract doc, the Web SDK's shipped code
(`frontend/src/lib/journey.ts` + `public/veritas.js`) or any of the three native
SDKs' event types disagree on event names or payload fields — and if the RN
bridge's native module name or event channel is spelled differently in any of
the four files that carry it. `docs/integration.html` is the reference; every
other source, veritas.js included, is checked against it. Cheap; run it on any
SDK or Web SDK change.

## Container

Deploy-affecting changes only — a `Dockerfile`, a requirements pin, or anything
that changes what the built image contains:

```sh
docker build -t veritas-api-check services/api
docker build -t veritas-face-check services/face      # ~2.8 GB, models baked in
bash cbx.sh up <name>                                 # compose builds both, then:
bash cbx.sh e2e <name>                                # the gate against the images
```

`cbx.sh up` is the honest version of this leg: compose builds both images from
the Dockerfiles and every other leg then runs against the containers, not
against the repo's python. A hand-rolled `docker run` on a spare port tests a
different thing than what ships.

## Known holes

Read this before claiming a surface is verified. Each of these is a place where
every gate can be green and the thing can still be broken:

- **iOS past the Linux half — hardware.** ~840 of `sdks/ios`'s 2,550 lines sit
  behind `#if canImport`: `AVFoundation` capture, the UIKit/SwiftUI overlays,
  BackgroundTasks. Linux compiles them out, so a symbol that exists only on a
  Mac passes `cbx.sh ios` and the `ios` CI job both. Needs Xcode; `--device` is
  the only gate that ever sees a camera.
- **Android instrumented tests — hardware.** 628 lines, compiled by three gates,
  run by none: no `/dev/kvm` on the box, so no AVD boots.
  `sdks/scripts/offline-queue-device-test.sh` additionally needs an Android host
  app that does not exist in this repo, and exits 0 without it.
- **The RN bridge's Swift half.** 948 lines under `sdks/react-native/ios/` are
  compiled by nothing: a real RN host app generates its own Xcode project and
  that host is never committed, so there is no Linux path to it at all. (The
  Kotlin half, 974 lines, is gated now.) `npm test` drives the TS bridge with an
  injected fake module, so the native module name and event-channel strings are
  still asserted nowhere.
- **Dashboard mutations.** The specs cover Overview, the Sessions list and the
  reviewer resolving a review with a note. API key mint/reveal/revoke,
  create-link, levels, webhooks, team and billing have no e2e.
- **The contract leg's last red.** `/v1` declares its errors now and the
  generator is throttled; the remaining findings are schemathesis's reading of
  Starlette's `405`. See API contract above.
- **The soak measures the in-memory API.** `cbx.sh load` runs against quick
  mode on the box: the state machine and the store, never Cloud Run, Cloud SQL
  or Gemini. A staging soak needs the `Load test` workflow pointed at a staging
  URL, which needs a staging project first (CLAUDE.md: one project today).
- **`scripts/promote.sh --rollback` at 100%.** It shifts `LATEST=0`, which only
  means anything while another revision still holds traffic — real at the 10%
  and 50% steps, a no-op after the last one, where the rollback is the
  `--to-revisions=<prev>=100` the script prints. Nothing calls promote.sh yet,
  which is how a hard `gcloud` parse error in it survived this long.
- **Nothing is a *required* check.** This repo's plan has no branch protection
  and no rulesets, so every job here is advisory — a red CI does not block a
  merge, and a merge to `main` deploys. The gates that actually stand between a
  bad change and production are the ones inside `cloudbuild.yaml`.

## Then

Fix and repeat until green → `scripts/dev-local.sh down` (or `bash cbx.sh down
<name>`) → conventional commit → push to `dev` → PR `dev -> main`. UI and
mobile PRs carry their screenshots or their run output in the body.
