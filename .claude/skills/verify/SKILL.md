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
| `frontend/` journey or capture | Unit → Stack → **Browser** (`journey` + `journey-blur`) |
| `frontend/` dashboard | Unit → **Browser** (`dashboard`, needs quick mode) |
| `frontend/public/veritas.js` (Web SDK) | Unit → Stack → **Browser** (`web-sdk`) + **Contract** |
| anything touching uploads, signed URLs, buckets, or `infra/terraform` CORS | **Storage** + **Browser** (`journey`) |
| `infra/terraform/` | **Infra** |
| `/v1` request or response shapes | **API contract** |
| `e2e/` itself — run.sh, a spec, playwright.config.ts, the fixtures | **Journey** + every **Browser** project the change touches |
| `sdks/android/` | **Android** |
| `sdks/ios/` | **iOS-linux** on the box, then **iOS** (Nasif) for anything Apple |
| `sdks/react-native/`, `sdks/README-contract.md`, `docs/integration.html` | **React Native** (which includes Contract) |
| `.github/workflows/`, `cloudbuild.yaml`, `Dockerfile`, `scripts/` | the legs the changed job runs, plus **Container** if it deploys |

Or, on the box, run the lot: `bash cbx.sh gate <name>` (after `up` and `quick`)
runs every surface the box can reach and names the two it cannot.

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
exception by design so a missed check never strands an applicant, and a
test-key session answers from sandbox templates. This asserts the models are
loaded, that the quality gate scores a sharp capture and a defocused one
differently, that rectify writes its object, that the portrait embeds (via the
ghost cross-check) and that every tamper signal is present.

Needs `up full` / `cbx.sh up` — quick mode has no face container.

## Browser

```sh
bash cbx.sh up <name>          # compose, for journey / journey-blur / web-sdk
bash cbx.sh spec <name> journey
bash cbx.sh spec <name> journey-blur
bash cbx.sh spec <name> web-sdk

bash cbx.sh quick <name>       # quick mode on :8001/:8089, for the dashboard
bash cbx.sh spec <name> dashboard
```

`journey` is the only gate that exercises the capture screens: Chromium replays
`e2e/fixtures/camera/*.y4m` as the webcam, so `getUserMedia` → the on-device
quality gate → a V4-signed PUT all run for real, and the object is read back out
of the bucket. `journey-blur` is the same walk with a defocused feed that must
be **refused** on the review screen — without it the first proves nothing.

Traces and video land in `e2e/artifacts/playwright/` on failure. Note the gate
is on the review screen ("Use this photo"), not the shutter — the shutter only
waits on the camera being ready.

## Infra

```sh
bash cbx.sh tf <name>          # terraform fmt + validate + trivy config
./infra/check.sh --fix         # rewrite formatting instead of failing on it
```

Offline — `init -backend=false`, no credentials, no state. Reviewed policy
exceptions live in `infra/terraform/.trivyignore`, each with a reason and a
revisit date.

## API contract

```sh
API_URL=http://localhost:8000 TEST_KEY=vk_test_localdevlocaldevlocal000 ./e2e/api-contract.sh
bash cbx.sh api-contract <name>  # ...on the box
```

Schemathesis generates cases from `/v1/openapi.json` — the same document
integrators build against — so it covers inputs nobody chose to write down.
Read-only operations by default; see the note in the script before widening it.
Installed into `.venv` by `scripts/setup.sh` (`e2e/requirements.txt`).

**It is red today, for a reason that predates it being runnable**: the published
schema under-declares its own error responses — operations documented as
`200, 422` answer `400` and `404` in practice. That is a real finding about the
contract integrators build against, not noise, and it is why this leg is not in
`cbx.sh gate`. Read the failures; do not widen the checks to silence them.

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

The overlay tests leave the applicant-facing guides in `e2e/artifacts/android/`.
Look at them, and put them in the PR for UI changes.

## iOS-linux

```sh
bash cbx.sh ios <name>       # swift build + swift test in a Linux container, on the box
```

Run this first on any `sdks/ios/` diff — it is the half that does not need a
Mac, and it covers ~1200 lines of pure Foundation (`JourneyClient`,
`OfflineUploadQueue`, the quality thresholds) that previously had no runnable
gate anywhere before a push. 20 tests, 3 of which skip themselves because they
need Apple frameworks.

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

## React Native

```sh
bash cbx.sh rn <name>        # build + test + example typecheck + pack guard + contract
```

Locally the same thing, from `sdks/react-native/`: `npm ci && npm run build &&
npm test && npm run example:typecheck`, then `python3
sdks/scripts/check-rn-package.py` and `check-event-contract.py` from the repo
root. Run `npm run build` first — `npm test` runs against `lib/`, so a stale
build passes against code you did not change.

The bridge's native halves (the Kotlin and Swift RN modules) are compiled by no
gate — see "Known holes" below.

## Contract

```sh
python3 sdks/scripts/check-event-contract.py
bash cbx.sh contract <name>  # ...plus the RN package guard, on the box
```

Fails if the Web SDK, the contract doc, or any of the three SDKs' event types
disagree on event names or payload fields. Cheap; run it on any SDK change —
including a change to `frontend/public/veritas.js`, which is the reference the
other three are checked against.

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

- **The RN bridge's native halves.** ~1400 lines of Kotlin and Swift RN module
  code are compiled by nothing — not CI, not crabbox, not any script. A syntax
  error there ships. `npm test` exercises the TS bridge with an injected fake
  module, so the module name and event-channel strings are asserted nowhere
  either.
- **Android instrumented tests.** Compiled now, run nowhere: no `/dev/kvm` on
  the box. `sdks/scripts/offline-queue-device-test.sh` additionally needs an
  Android host app that does not exist in this repo, and exits 0 without it.
- **iOS past the Linux half.** Capture, the overlays, BackgroundTasks — Mac only.
- **The selfie/liveness capture screen.** `journey` stops after the document
  front. No browser e2e bursts frames from `getUserMedia` on the selfie screen.
- **Dashboard mutations.** The specs cover Overview and the Sessions list. API
  key mint/reveal/revoke, create-link, levels and webhooks have no e2e.
- **`/v1`'s published error responses.** See API contract above.
- **Nothing is a *required* check.** This repo's plan has no branch protection
  and no rulesets, so every job here is advisory — a red CI does not block a
  merge, and a merge to `main` deploys. The gates that actually stand between a
  bad change and production are the ones inside `cloudbuild.yaml`.

## Then

Fix and repeat until green → `scripts/dev-local.sh down` (or `bash cbx.sh down
<name>`) → conventional commit → push to `dev` → PR `dev -> main`. UI and
mobile PRs carry their screenshots or their run output in the body.
