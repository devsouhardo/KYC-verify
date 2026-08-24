# Veritas mobile SDKs

Native KYC capture for iOS, Android, and React Native. One shared contract —
[README-contract.md](README-contract.md) — three packages built against it.
DEVIATIONS.md settled this as full native capture rather than a webview
wrapper (G8); each SDK drives `/j/*` directly and owns its own camera UI.

## Workspace layout

| Package | Path | What it is |
|---|---|---|
| iOS | `ios/` | Swift Package (`VeritasSDK`) — AVFoundation document front/back capture, edge guide, quality gate, and signed PUT |
| Android | `android/` | Android library (`com.veritas:veritas-sdk`) — CameraX document + selfie/liveness capture with edge guide and quality gate ([README](android/README.md)) |
| React Native | `react-native/` | `@veritas/react-native` — bridges the two native modules above and forwards the shared lifecycle event contract; no capture UI of its own ([package guide](react-native/README.md)) |

iOS and Android ship document + selfie capture; React Native is a thin bridge
over those native modules. The RN package owns no camera UI: it starts the
platform flow and forwards `ready`, `step`, `completed`, and `error` using the
same payload keys as the Web SDK. Both native modules use the contract's
Laplacian-variance / saturated-pixel gate and fetch its thresholds from
`GET /j/session`.

## iOS document capture

```swift
let sdk = VeritasSDK(token: sessionToken)
let client = sdk.journeyClient(baseURL: verifyBaseURL)
client.bootstrap { result in
    let boot = try! result.get()
    let capture = DocumentCapture(client: client, policy: boot.quality)
    capture.onQuality = { quality in
        overlay.quality = quality       // green only when the frame is ready
    }
    try? capture.configure()
    try? capture.start()
    capture.captureAndUpload(kind: "doc-front", docType: "bd_nid_smart") { result in
        // A failed quality verdict is a retake; no upload is spent.
        _ = result
    }
}
```

The preview is exposed as an `AVCaptureVideoPreviewLayer`; add it to the host
view and place `EdgeGuideOverlay` (or `EdgeGuideOverlayView` in SwiftUI) above
it. The still is re-scored immediately before upload, sent to the signed URL,
and purged from the SDK's temporary buffer after PUT confirmation. No image is
written to app storage. The SDK remains callback-compatible with iOS 14 and
also exposes async client conveniences on iOS 15+.

## Versioning

Each package is versioned and released **independently** — semver
(`MAJOR.MINOR.PATCH`); Android and React Native start at `0.1.0`, while iOS
is `0.2.0` after adding document capture. A breaking change to one platform's
public API bumps only that package's major version, not the others'.

The three packages share one thing that must never drift independently: the
[event contract](README-contract.md#events). A breaking change there (new
required field, renamed event) is a major bump **across all three**,
released together.

## Release policy

- Tag per package: `ios/vX.Y.Z`, `android/vX.Y.Z`, `rn/vX.Y.Z`.
- Pre-1.0 (current): any release may contain breaking changes; changelog
  entries call them out, no deprecation window required.
- Post-1.0 (once a package ships real capture): deprecate before removing,
  minor releases stay additive, and `sdks/scripts/check-event-contract.py`
  must pass before any tag — it's also wired into CI (see below).

## CI

`.github/workflows/sdks.yml` builds all three package scaffolds and runs
the event-contract check on every PR/push touching `sdks/`.

## Native device release gate

`.github/workflows/sdk-device-rig.yml` runs the React Native example's full
Maestro journey on Android emulator API 35 and 36 plus an iOS Simulator. Each
matrix job starts the seeded local sandbox API, mints and exports
`VERITAS_SESSION_TOKEN`, then runs `npm run example:host` from
`sdks/react-native`. The generator writes the clean native host to
`react-native/example/.generated/VeritasBridgeHost`; the job retains a screen
recording, final event-log screenshot, Maestro output, and API log for 14 days.
The matrix uses the checked-in flow at
[`react-native/example/.maestro/journey.yaml`](react-native/example/.maestro/journey.yaml);
the fixture path offered by the native coordinator is still a real `/j/*`
session, upload, extraction, confirmation, and liveness run when an emulator
has no camera.

The repository's `dev` branch ruleset must require the exact check
`SDK Device E2E / Required device rig`. Require this aggregate check rather
than the platform matrix checks: it remains a stable branch-protection name
while every matrix entry is still required by the aggregate job. The workflow
always creates the stable aggregate check, while its changes detector runs the
matrix only for `sdks/**` or rig-workflow changes. Therefore an SDK version bump
cannot merge without fresh Android and iOS device evidence, while unrelated PRs
are not charged emulator minutes. A failed or unavailable emulator is a failed
gate; the workflow never substitutes a mocked device result.

To generate the host locally, first mint a sandbox session and export its token,
then run the #72 generator from the React Native package directory:

```sh
cd sdks/react-native
export VERITAS_SESSION_TOKEN='<token from POST /v1/sessions>'
export VERITAS_BASE_URL='http://10.0.2.2:8000' # Android emulator
npm run example:host
# Native project: example/.generated/VeritasBridgeHost
```

## Offline queue and 2G verification

Document and selfie frames are JPEG-compressed before upload. A temporary
network failure queues the compressed frame in app-private storage. Android's
WorkManager and iOS's BGTaskScheduler retry with network constraints and
exponential backoff; signed upload URLs are requested again after relaunch.
The queue emits a persisted expiry event that the host maps to
`completed:expired` and a re-invite prompt. For sessions whose uploads drain,
the queue retains an app-private decision continuation until its async poll
callback observes a terminal result; a relaunch resumes that continuation
without guessing a decision.

The reproducible Android path covers queue persistence, an offline kill and
relaunch, reconnect, and the emulator's GSM/GPRS profile. It needs a booted
AVD and, for the host-process portion, its package name:

```sh
VERITAS_ANDROID_PACKAGE=com.example.host \
  VERITAS_CAPTURE_COMMAND='your-host-capture-command' \
  VERITAS_DECISION_FILE=files/veritas-events.log \
  sdks/scripts/offline-queue-device-test.sh
```

Without `VERITAS_ANDROID_PACKAGE`, the script still runs the real Android
instrumentation tests for durable queue and expiry behavior and reports that
the host process steps were not run. With a host package, both
`VERITAS_CAPTURE_COMMAND` (one offline capture) and the app-private
`VERITAS_DECISION_FILE` marker written by the `awaitDecision` completion
callback are required; the script fails if no terminal `completed` event is
recorded after reconnect. The iOS queue route is covered by
`swift test`; register the queue's BGTaskScheduler identifier in the host's
`BGTaskSchedulerPermittedIdentifiers` before device testing.
## Publishing and dry-runs

The SDK publish workflow should call the package-level checks on pull requests:
Maven publication task graph, CocoaPods lint, SwiftPM archive, and `npm publish
--dry-run`. A package tag (`android/vX.Y.Z`, `ios/vX.Y.Z`, or `rn/vX.Y.Z`)
enables the corresponding release job. Android signs the Maven publication
with an in-memory PGP key; CocoaPods uses its trunk token; npm publishes with
trusted provenance; and SwiftPM archives are attached to the signed release
tag. All credentials are GitHub Actions secrets or environment variables,
never literals in Gradle, podspecs, package manifests, or docs.

Run the same local checks that do not need release credentials from the repo
root:

```sh
python3 sdks/scripts/check-event-contract.py
python3 sdks/scripts/publish-dry-run.py
```

The local script is deliberately a dry-run only: it builds the RN tarball,
checks its package boundary, validates the iOS Swift package metadata, and
prints the Android publication command without contacting a registry.

Android's Gradle `maven-publish` release uploads through the Central Portal
OSSRH Staging API. Because that plugin uploads Maven files one at a time, the
same CI job and source IP must also call
`POST https://ossrh-staging-api.central.sonatype.com/manual/upload/defaultRepository/<namespace>`
after the Gradle task, using the namespace registered in Central Portal; the
Gradle task alone does not transfer the deployment to the Publisher Portal.
