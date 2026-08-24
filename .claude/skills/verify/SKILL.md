# verify

Verify-before-ship loop for this repo. Run after building any feature, before
declaring done or opening a PR.

**Run the legs your diff touches, and only those.** Verifying an API change on
an iPhone is theatre; shipping a capture change without one is negligence.

| If the diff touches | Run |
|---|---|
| `services/api/`, `services/face/`, `migrations/` | Unit → Stack → **Journey** → Storage |
| `frontend/` journey or capture | Unit → Stack → **Browser** (`journey` + `journey-blur`) |
| `frontend/` dashboard | Unit → **Browser** (`dashboard`, needs quick mode) |
| `frontend/public/veritas.js` (Web SDK) | Unit → Stack → **Browser** (`web-sdk`) |
| anything touching uploads, signed URLs, buckets, or `infra/terraform` CORS | **Storage** + **Browser** (`journey`) |
| `infra/terraform/` | **Infra** |
| `/v1` request or response shapes | **API contract** |
| `sdks/android/` | Unit → **Android** |
| `sdks/ios/` | **iOS** (Nasif) |
| `sdks/react-native/`, `sdks/README-contract.md`, `docs/integration.html` | **Contract** + `npm test` |
| deploy wiring (`Dockerfile`, `cloudbuild*.yaml`, `infra/`) | all of the above, plus Container |

A verifier sub-agent should run the legs fresh — the builder checking its own
work misses what a clean session catches.

## Unit

```sh
./scripts/check.sh          # api + face pytest, frontend tsc — the ci-dev gate, locally
```

If it passes, CI passes. Add a focused test for the change if none covers it.
Heavy? `bash cbx.sh test <name>` runs it on the box.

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
  GUI_URL=http://localhost:8088 GCS_URL=http://localhost:4588 ./e2e/run.sh
bash cbx.sh e2e <name>           # ...on the box
```

API journeys + the no-browser door + storage + the GUI screenshot walk. For UI
changes, also screenshot the specific screen with the playwright CLI **and look
at it** — a valid PNG of an error screen passes every automated check.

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
API_URL=... TEST_KEY=... ./e2e/api-contract.sh
```

Schemathesis generates cases from `/v1/openapi.json` — the same document
integrators build against — so it covers inputs nobody chose to write down.
Read-only operations by default; see the note in the script before widening it.

## Android

```sh
./sdks/scripts/android-e2e.sh                              # in-process fake /j/…
API_URL=http://10.0.2.2:8000 TEST_KEY=vk_test_localdevlocaldevlocal000 \
  GCS_URL=http://10.0.2.2:4588 ./sdks/scripts/android-e2e.sh   # against `up full`
./sdks/scripts/android-e2e.sh --testlab                    # real devices, billed
```

Needs an emulator or a plugged-in phone. **Not runnable on crabbox** — no
`/dev/kvm` there, so no AVD boots. The box still runs the compile/unit/lint
half (`bash cbx.sh android <name>`), which is what CI gates on.

The overlay tests leave the applicant-facing guides in `e2e/artifacts/android/`.
Look at them, and put them in the PR for UI changes.

## iOS

```sh
./sdks/scripts/ios-e2e.sh            # swift test + an iOS Simulator build/test
./sdks/scripts/ios-e2e.sh --device   # ...on a real iPhone
```

macOS only, so this is [@nasifsafwan](https://github.com/nasifsafwan)'s leg —
he has the only Mac and the only iPhone (setup in `CONTRIBUTING.md`). Paste the
run into the PR. The `ios` CI job is green on Linux only because every Apple
framework is behind `#if canImport(…)`, so Linux compiles the capture *out* —
this script is what builds it, and `--device` is the only thing that touches a
camera, because the Simulator has none.

## Contract

```sh
python3 sdks/scripts/check-event-contract.py
```

Fails if the Web SDK, the contract doc, or any of the three SDKs' event types
disagree on event names or payload fields. Cheap; run it on any SDK change.

## Container

Deploy-affecting changes only:

```sh
docker build services/api && ...rerun Journey against the container on :18080
```

## Then

Fix and repeat until green → `scripts/dev-local.sh down` (or `bash cbx.sh down
<name>`) → conventional commit → push to `dev` → PR `dev -> main`. UI and
mobile PRs carry their screenshots or their run output in the body.
