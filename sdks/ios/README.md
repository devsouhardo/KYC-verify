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

The full liveness XCTest can run against a quick dev-local stack after
`scripts/dev-local.sh up`:

```sh
VERITAS_IOS_API_URL=http://127.0.0.1:8000 \
VERITAS_IOS_API_KEY=vk_test_localdevlocaldevlocal000 \
xcodebuild test -scheme VeritasSDK \
  -destination 'platform=iOS Simulator,name=iPhone 17e' \
  -only-testing:VeritasSDKTests/VeritasSDKTests/testLivenessFlowAgainstDevLocalReachesDecision
```

The maintainer-machine Xcode/Simulator route is also documented in the
[repository contribution guide](../../CONTRIBUTING.md).
