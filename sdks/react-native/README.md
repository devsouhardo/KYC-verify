# `@veritas/react-native`

React Native event bridge for the native Veritas iOS and Android SDKs. The
bridge has no webview and no capture UI of its own: the platform module owns
camera permissions, native document/selfie capture, signed uploads, and the
`/j/face` challenge loop. JavaScript receives the same four lifecycle events
as the Web SDK.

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

`example/` is a small host app screen that mounts the bridge and renders a
timestamped event log. Set `VERITAS_SESSION_TOKEN` and
`VERITAS_BASE_URL` in its native build configuration, then run it on a real
Android emulator and an iOS Simulator to exercise the sandbox journey. Save
the screen recording and the event-log diff as PR evidence; the SDK never
pretends a simulator run passed when the required device is unavailable.

## Contract check

From the repository root:

```sh
python3 sdks/scripts/check-event-contract.py
cd sdks/react-native
npm ci --no-audit --no-fund
npm run build
npm test
npm pack --dry-run
```
