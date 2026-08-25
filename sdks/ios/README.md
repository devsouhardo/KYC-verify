# Veritas iOS SDK

The Swift package implements the native `/j/…` journey capture contract. It
uses the front camera for the selfie burst, uploads each JPEG through the
signed/local PUT returned by `/j/upload-url`, and submits the cumulative frame
count to `/j/face`.

## Selfie + active liveness

```swift
let client = sdk.journeyClient(baseURL: apiURL)
let liveness = LivenessCapture(client: client)

try liveness.configure()
let preview = liveness.makePreviewLayer()
cameraView.layer.addSublayer(preview)

liveness.start(
    onPhase: { phase, challenge in
        faceGuide.show(phase: phase, challenge: challenge)
        titleLabel.text = challenge.map { promptMessage($0.prompt) } ?? "Hold still…"
        hintLabel.text = challenge.flatMap(challengeGuidance)
    },
    onResult: { result in
        switch result {
        case .success(let decision): showResult(decision.status)
        case .failure(let error): showCaptureError(error)
        }
    }
)
```

The flow records a six-frame hold-still burst, then ten frames for each
server-issued turn prompt. Frame indices stay continuous (`0…5`, `6…15`, …),
and the `/j/face` request always reports every frame uploaded so far. A failed
turn returns a new prompt plus applicant-facing corrective guidance; internal
reason values and scores are never shown.

`LivenessCapture` always has a wide-angle front-camera path. On hardware that
exposes TrueDepth, the package opportunistically enables depth delivery as an
enhancement; TrueDepth is never required, including on simulators and devices
without a depth camera. `FaceGuideOverlay` mirrors the preview direction and
provides an oval, turn-side wash, chevron, accessibility label, and a static
reduced-motion state.

No image is written to the app's storage. Encoded frames remain in memory only
until the signed PUT completes, then the temporary buffer is zeroed and
released.

## Build and verify

```sh
swift test
xcodebuild test -scheme VeritasSDK \
  -destination 'platform=iOS Simulator,name=iPhone 17e'
```

The full liveness XCTest is the only one here that drives a real `/j`; the rest
speak to the in-package `FakeJourneyServer`. It skips unless `VERITAS_IOS_API_URL`
is set, and it must be run through `swift test` — `xcodebuild` does not forward
this shell's environment into the Simulator test process, so the same variables
on an `xcodebuild test` line are inert and the test skips there regardless. After
`scripts/dev-local.sh up`:

```sh
VERITAS_IOS_API_URL=http://127.0.0.1:8000 \
  swift test --filter testLivenessFlowAgainstDevLocalReachesDecision
```

Nothing in that test needs iOS, so it also runs on Linux — that is how crabbox
gets the iOS SDK in front of the real journey (`cbx.sh ios`, against compose).
`VERITAS_IOS_API_KEY` defaults to the seeded `vk_test_localdevlocaldevlocal000`.

The maintainer-machine Xcode/Simulator route is also documented in the
[repository contribution guide](../../CONTRIBUTING.md).

## Offline queue and low-bandwidth mode

`JourneyClient.putOrQueue` JPEG-compresses a frame and writes it to the
app-private `OfflineUploadQueue` when the signed-slot request or PUT is
unavailable. The queue stores metadata and compressed bytes durably (and marks
its Application Support directory excluded from backup), requests a
fresh signed slot after relaunch, and uses exponential persisted backoff while
`BGTaskScheduler` supplies background execution. Register the stable identifier
in the host app's `BGTaskSchedulerPermittedIdentifiers`, then call the static
registration API from `AppDelegate` during application launch. Registration at
this point is required: constructing a capture queue later does not register a
launch handler.

The SDK's documented default identifier is
`com.veritas.sdk.offline-upload`. The host must expose it in `Info.plist` (the
#72 React Native host generator adds this entry exactly):

```xml
<key>BGTaskSchedulerPermittedIdentifiers</key>
<array>
  <string>com.veritas.sdk.offline-upload</string>
</array>
```

For a Swift AppDelegate:

```swift
import VeritasSDK

func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
) -> Bool {
    OfflineUploadQueue.registerBackgroundTask()
    // Continue host/React Native initialization only after registration.
    return true
}
```

For the React Native 0.76 Objective-C++ AppDelegate used by the repository host:

```objc
#import <VeritasSDK/VeritasOfflineUploadQueue.h>

- (BOOL)application:(UIApplication *)application
    didFinishLaunchingWithOptions:(NSDictionary *)launchOptions
{
  VeritasRegisterOfflineUploadBackgroundTask();
  return [super application:application didFinishLaunchingWithOptions:launchOptions];
}
```

The static registration call is idempotent within a process. Its handler
creates and retains a queue at the SDK's stable default Application Support
root until drain completion or task expiration, so it remains valid even when
no capture/module object survived the relaunch.

After relaunch, call `drain` while the app is active and consume
`consumeEvents()`. An expired queued session yields the contract's
`completed:expired` event and `requiresReinvite`; the host should show its
re-invite prompt and ask its backend to mint a new session. The Android
offline, kill/relaunch, reconnect, and 2G-profile command path is documented
in [`sdks/scripts/offline-queue-device-test.sh`](../scripts/offline-queue-device-test.sh)
for the Android device rig; iOS queue persistence is covered by `swift test`
and the BGTaskScheduler route on a host app's simulator/device.

After the queue reports its uploads delivered, construct a new queue and resume
the matching `decisionContinuations` entry. `.document`, `.confirm`, and a face
challenge require foreground host UI; seed it with the continuation's
`kind`/`docType` or `frameCount` so the first side or selfie burst is not
repeated. The app-private continuation remains when the server is still pending
and is removed only after completion. Only the server's terminal status is
surfaced as a decision.

## Distribution dry-runs

The CocoaPods specification is checked in at
[`VeritasSDK.podspec`](VeritasSDK.podspec). With CocoaPods installed, lint the
working tree without credentials before opening a release PR:

```sh
pod lib lint VeritasSDK.podspec --allow-warnings --skip-tests
swift package dump-package
swift package archive-source --output VeritasSDK-0.2.0.zip
```

The release workflow repeats those checks on every SDK change. A package tag
(`ios/vX.Y.Z`) is the SwiftPM distribution boundary; the maintainer signs the
tag and the workflow publishes the matching CocoaPods spec. The workflow reads
`COCOAPODS_TRUNK_TOKEN` and `SWIFTPM_GPG_PRIVATE_KEY` only from GitHub Actions
secrets. No token or signing key belongs in this repository.
