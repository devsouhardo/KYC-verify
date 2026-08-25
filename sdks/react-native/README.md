# `@veritas/react-native`

React Native event bridge for the native Veritas iOS and Android SDKs. The
bridge has no webview. The platform module owns camera permissions, native
document/selfie capture, signed uploads, and the `/j/face` challenge loop.
JavaScript receives the same four lifecycle events as the Web SDK.

## Usage

The session token is the last path segment of the URL returned by
`POST /v1/sessions`. Pass the token and the verify origin over your app's
authenticated channel; do not put an API key in the app.

```tsx
import { Veritas } from "@veritas/react-native";

const verification = Veritas.mount({
  token: sessionToken,
  baseURL: "https://verify.example",
  onEvent: (type, payload) => eventLog.push({ type, payload }),
  onComplete: ({ status }) => showPendingState(status),
  onError: ({ code }) => showRetry(code),
});

// On screen unmount or navigation away:
verification.unmount();
```

When the existing Web-SDK session URL is already available, `url` is accepted
and its origin/token are derived automatically:

```ts
const verification = Veritas.start({ url: session.url, onEvent });
```

The repository example opts into the bundled native coordinator with
`autoCapture: true`. It presents consent, document front/back capture,
extraction, confirmation, and selfie liveness in that order, while keeping the
event surface above unchanged. Production hosts can omit the option and supply
their own native navigation around the same SDK capture classes.

The coordinator names its `step` events after the Web SDK's own route
vocabulary — `consent`, `capture`, `extracting`, `confirm`, `selfie`,
`result` — so a customer's analytics keeps working when the same journey moves
from the web embed to this bridge. The first `step` after `ready` is the
session's own next step from `GET /j/session` (`document` or `face`), which is
what a host without the coordinator sees on its own.

`onEvent` is called as `(type, payload)` with exactly these payload keys:

| Event | Payload |
| --- | --- |
| `ready` | `{ status }` |
| `step` | `{ name }` |
| `completed` | `{ status }` |
| `error` | `{ code }` |

There is no `unsupported_browser` event on native platforms. A missing,
expired, or unloadable session reports `{ code: "unavailable" }`.

## Native installation

The package registers a module named `VeritasNative` and listens on the
`VeritasEvent` channel. Add the platform source from this package to the host
app's native target, then link the corresponding native SDK (`sdks/ios` as a
Swift package on iOS; `sdks/android` as the Android library). The module's
`start` method bootstraps the session and forwards capture-coordinator events;
the platform capture classes remain the source of camera and upload behavior.

React Native's `NativeEventEmitter` requires the native module to implement
`addListener` and `removeListeners`; both included adapters do so.

Because capture is native, the host app carries the camera declarations: an
`NSCameraUsageDescription` string in the iOS `Info.plist`, and the
`android.permission.CAMERA` entry the bridge's own manifest already merges into
the Android host.

Offline capture uses the iOS SDK's stable BGTaskScheduler identifier
`com.veritas.sdk.offline-upload`. iOS hosts must add that value to
`BGTaskSchedulerPermittedIdentifiers`; the #72 `example-host` generator writes
the exact key/value into the generated host `Info.plist`. The generated
Objective-C++ `AppDelegate.mm` must import
`<VeritasSDK/VeritasOfflineUploadQueue.h>` and call
`VeritasRegisterOfflineUploadBackgroundTask();` at the start of
`application:didFinishLaunchingWithOptions:`, before React Native launch work.
Queue construction does not register the handler. The native module drains
persisted jobs before `autoCapture`, then reopens the native coordinator at the
stored document/confirm/face stage (including document kind and selfie frame
count) or emits the terminal event.

For a repository-local React Native example host that uses CocoaPods, the
SwiftPM target can be exposed without adding native SPM support to the
generated Xcode project. Add the checked-in wrapper podspec to the host's
`Podfile` and run `pod install`:

```ruby
pod 'VeritasSDK', :path => '/path/to/veritas-serverless/sdks/react-native/example'
```

The wrapper is intentionally repository-local: its `Sources/VeritasSDK`
entries point at the implementation in `sdks/ios/Sources/VeritasSDK`, so the
Swift package remains the source of truth. The React Native podspec declares
`VeritasSDK` as its native module dependency.

## Example app

`example/` is a small host app screen that mounts the bridge, opts into the
native coordinator, and renders a timestamped event log. Set
`VERITAS_SESSION_TOKEN` and `VERITAS_BASE_URL` in its native build
configuration, then run it on a real Android emulator and an iOS Simulator to
exercise the sandbox journey. Save the screen recording and event-log diff as
PR evidence; when a simulator has no camera device, the native screen
explicitly offers a local sandbox JPEG fixture while physical devices use the
camera path.

`example/` is repository-local and is deliberately left out of the published
tarball: its `Sources/VeritasSDK` entries are symlinks into `sdks/ios`, and
`npm pack` drops symlinks rather than following them, so shipping the host
would publish a podspec pointing at sources the tarball never carried.
`sdks/scripts/check-rn-package.py` holds that line in CI.

## Contract check

`check-event-contract.py` also pins the two strings the bridge is built on — the
native module name (`VeritasNative`) and the event channel (`VeritasEvent`) —
across `src/index.ts`, the Kotlin module, the Swift module and its Objective-C
registration. Every test here injects a fake native module, so nothing in
`npm test` ever resolves the real one: without that check a rename in any one of
the four files shipped a bridge that is dead on device with the suite green.

The Android half compiles on its own (`android/settings.gradle`), which is what
finally puts its Kotlin in front of a compiler:

```sh
sdks/android/gradlew -p sdks/react-native/android assembleDebugAndroidTest
```

From the repository root:

```sh
python3 sdks/scripts/check-event-contract.py
cd sdks/react-native
npm ci --no-audit --no-fund
npm run build
npm test
npm run example:typecheck
cd ../..
python3 sdks/scripts/check-rn-package.py
```
