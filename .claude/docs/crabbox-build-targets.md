---
kind: doc
domain: [epic-cycle]
status: adopted
type: analysis
links: [sdks/android/README.md, cbx.sh, docker-compose.yml]
---

# What the crabbox box can build, and what it can't

Probed on the live box on **2026-08-24** to settle two questions: can the mobile SDKs
build there, and is `floci-gcp` worth adopting as the GCP emulator. Everything below is
a measured result, not a reading of docs.

## The box

`ubuntu-8gb-hel1-1`, 16 cores, 30 GB RAM, 248 GB free. Rootless docker, mise-managed
toolchains (java 21, node 24, python 3.12), **no sudo**.

Two facts drive every decision here:

- `/dev/kvm` does not exist and `grep -c 'vmx\|svm' /proc/cpuinfo` is `0` — a Hetzner
  cloud VM exposes no nested virtualisation.
- There is already an Android SDK at `~/Android/Sdk` (2.6 GB: build-tools 35.0.0 +
  36.0.0, platforms/android-36, platform-tools, ndk, cmake, accepted licenses) — but
  **no `emulator` package and no `system-images`**.

## Android — yes, everything except instrumented tests

`gradle build` in `sdks/android` is **BUILD SUCCESSFUL in 1m 46s** cold (100 tasks:
both AARs, `testDebugUnitTest` + `testReleaseUnitTest`, `lintDebug`), 15 s warm. It
worked with nothing but `ANDROID_HOME=$HOME/Android/Sdk` set; AGP pulled the missing
`android-35` platform itself against the pre-accepted licenses.

The box had no `gradle` binary, so a Gradle wrapper was generated and committed to
`sdks/android/` — that removes the bootstrap problem entirely instead of scripting
around it, and it pins one version (8.9, AGP 8.7's floor) across CI, the box and
laptops. `.github/workflows/sdks.yml` now runs `./gradlew build` and no longer pins
`gradle-version`. Wired up as `bash cbx.sh android <name>`.

`connectedAndroidTest` cannot run there and should not be made to. No KVM means no
hardware acceleration, and Google's emulator refuses x86 system images without it;
the ARM-on-x86 fallback boots in tens of minutes and would never hold a CameraX test
steady. Installing the `emulator` package would not change that. The escape hatches,
in order of laziness: a plugged-in device on a laptop (what the suite is written for —
it defaults to an in-process fake `/j/…`), then Firebase Test Lab if it ever has to
gate CI, since it is real devices inside the GCP project we already pay for.

## iOS — the Linux half on the box, the Apple half on a Mac

Nothing Apple builds on Linux. `sdks/ios` still compiles on `ubuntu-latest` after
capture landed (G8.4/G8.5) only because every Apple framework sits behind
`#if canImport(…)` — which means Linux compiles the capture *out*, and the
`AVFoundation`/`UIKit`/`BackgroundTasks` paths are built nowhere but a Mac. The CI
job proves the package builds, not that the SDK does. The repo is **private**, so
GitHub's macOS runners bill at 10× Linux minutes — the gate belongs on
[@nasifsafwan](https://github.com/nasifsafwan)'s Mac, the only Mac and only iPhone on
the team. Revisit only if the iOS surface gets big enough that 10× minutes beat a
human in the loop.

What the box *can* do, and now does: `bash cbx.sh ios <name>` runs
`swift test` inside a `swift:5.9-jammy` container against `sdks/ios` — the exact
half CI compiles, 20 tests in ~4 s warm, 3 of them skipping themselves for the
`#if canImport` reason above. Probed 2026-08-25: the box has no `swift` on PATH
and never will, but it has Docker, and `sdks/ios/.build` is already a sync
exclude so nothing leaks back. It is not a substitute for the Mac gate; it is
the difference between "1200 lines of pure-Foundation Swift have no gate before
a push" and "they have one".

## floci-gcp — adopted, together with the signed-URL fallback removal

`floci/floci-gcp:latest` (v0.7.0, 366 MB, MIT, Quarkus native — starts in 28 ms,
~13 MiB idle) serves 24 services on port 4588 over both REST and gRPC. Probed from
inside the running `api` container, against the same client libraries the API imports:

| Path | Result |
|---|---|
| `create_bucket`, `upload_from_string`, `download_as_bytes`, `exists`, `list_blobs(prefix)`, `delete` | pass — every call `app/storage.py` makes |
| `generate_signed_url(v4, PUT)` + a real `PUT` to it, then read-back | **pass** |
| `generate_signed_url(v4, GET)` + a real `GET` | **pass** |
| Cloud Tasks `create_queue`, `create_task` (HTTP target), `list_tasks`, `get_queue`, `resume_queue`, `run_task`, OIDC-token target | RPCs all pass |
| Cloud Tasks actually delivering to the target URL | **fail — never dispatched** |

14/14 on the storage and enqueue paths; the one gap is delivery.

**Why it mattered.** `emulated()` in `app/storage.py` used to give up on signed URLs,
because fake-gcs-server could not mint them, and route the journey through
`/j/upload-local` instead. The box's API log proved it: every e2e walk showed
`PUT /j/upload-local/doc-front`, never a bucket PUT. The browser→bucket upload that
production runs on had never been exercised by a test. floci closed that.

**What it does not fix.** Cloud Tasks is a control plane only — `run_task` returns the
task and the target is never called (confirmed: zero hits on the task's URL after
forcing a run). So `create_task` in `webhooks.py` and `notify/delivery.py` becomes
reachable, but the delivery leg still needs the local `outbox` store. No Document AI
at all, so the extraction ladder's cloud gate stays mocked. `cloudsql` there is the
admin API, not a server — `postgres:16` stays.

**CORS, the thing that made it viable.** floci honours per-bucket CORS exactly as GCS
does: set `bucket.cors` through the client and the preflight comes back with the right
`Access-Control-Allow-*` headers — and so does the actual PUT response, which is the
half that browsers reject silently. Terraform already puts that rule on the real
uploads bucket, so `app/main.py` now applies the same one to the emulated bucket from
the same variable (`VERIFY_BASE_URL` is Terraform's `verify_origin`). Without it the
browser never reaches the upload and nothing in the API log explains why.

## What shipped

- `docker-compose.yml`: `gcs` is `floci/floci-gcp:latest` on 4588. `STORAGE_PUBLIC_HOST`
  is the browser-reachable host the URLs are signed for; the API reaches the emulator
  over the compose network and the applicant cannot.
- `app/storage.py`: signs with an ephemeral per-process key (floci does not verify
  signatures, so the key only has to exist) and against the public endpoint. The
  hand-rolled emulated `signed_get_url` is gone — one code path now.
- `app/routers/journey.py`: `/j/upload-local` is quick-mode only. Compose signs for
  real, same as the cloud.
- `e2e/storage-signed.sh`: the new gate — URL is absolute and V4-signed, the preflight
  is answered, the PUT is accepted **and its response carries allow-origin**, the object
  lands byte-identical, and the state gate still refuses a selfie from the document
  step. Runs against compose and against a deployed API unchanged, so `ci.yml` gates it
  before main (floci as a service container) and `cloudbuild.yaml` re-runs it against
  real GCS after every deploy.

Cloud Tasks was deliberately left alone. Routing compose webhooks at floci would break
`smoke.sh`, which asserts on delivered webhook events — floci stores tasks and never
dispatches them, so the local outbox is strictly the better test.

Verified on the box: full `e2e/run.sh` green; a real Chromium at `localhost:8088`
cross-origin XHR-PUT to `localhost:4588` returned 200; `scripts/check.sh` green; and
the CI job shape (fresh DB → alembic → uvicorn → standalone floci) reproduced green.

## Timeline

- **2026-08-24** — probed the box; added the Gradle wrapper + `cbx.sh android`.
- **2026-08-25** — probed swift-in-Docker (works) and added `cbx.sh ios`;
  added `sql` (throwaway Postgres on :5434), `face` (the container's own
  gate), `contract`, `api-contract` and `gate`. `android` now also runs
  `assembleDebugAndroidTest`, which is the only thing that compiles the
  instrumented sources.
  Then adopted floci-gcp with the signed-URL fallback removal, added the
  `storage-signed` e2e leg and its pre-main CI gate, taught
  `check-event-contract.py` to read the three SDK sources, and added the
  `android-e2e.sh` / `ios-e2e.sh` gates.
