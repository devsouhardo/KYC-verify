# React Native example host generator

This screen mounts `@veritas/react-native` and prints every Web-SDK-shaped
event as a line containing the event name and its exact payload keys. It opts
into the native coordinator, which walks consent, document front/back capture,
extraction, confirmation, selfie liveness, and the final decision using the
linked iOS/Android SDKs; the screen is not a second capture implementation.

The repository keeps this screen and the native bridge sources checked in, and
generates the disposable React Native host project on demand. This keeps a
clean clone runnable without committing machine-specific `android/`, `ios/`,
Pods, or Gradle state.

Configure a sandbox session before launching. The session token is the only
credential accepted by the host; never put an API key in the app bundle:

```sh
export VERITAS_SESSION_TOKEN='<token from POST /v1/sessions>'
export VERITAS_BASE_URL='http://10.0.2.2:8000' # optional; Android default
cd sdks/react-native
npm ci --no-audit --no-fund
npm run example:android
```

`example:android` builds and packs the bridge, runs the pinned React Native CLI
generator, installs that tarball as a real package tree, writes `index.js`,
`app.json`, and the environment-inlining Babel plugin, lets standard React
Native autolinking own `VeritasReactNative`, links the local Android SDK
project with `implementation`, pins NDK `27.1.12297006`, then boots the host.
The generated files and tarball live under `example/.generated/` and are
ignored by Git. To generate/configure without launching a device, run
`npm run example:host` (the token is still required so accidental app runs do
not silently use an empty session).

For an iOS Simulator, use the host-reachable API URL and run:

```sh
export VERITAS_BASE_URL='http://127.0.0.1:8000'
npm run example:ios
```

The generator adds only the repository-local Swift wrapper pod before
`pod install`; standard React Native autolinking discovers the bridge from the
installed tarball:

```ruby
pod 'VeritasSDK', :path => '/path/to/veritas-serverless/sdks/react-native/example'
```

The wrapper podspec uses the `sdks/ios` source files through its local
`Sources/VeritasSDK` symlink view; no SwiftPM package needs to be added to the
generated host's Xcode project. The generator also adds
`NSCameraUsageDescription`, the bridge's Android camera permission, and the
`com.veritas.sdk.offline-upload` identifier to
`BGTaskSchedulerPermittedIdentifiers` for the iOS offline queue.
When the iOS SDK includes #71's static background-task registration API, the
generator also imports the SDK's public `VeritasOfflineUploadQueue.h` shim in
`AppDelegate.mm` and calls `VeritasRegisterOfflineUploadBackgroundTask()`
before React Native launch work.

React Native 0.76.9 vendors fmt 11.0.2, whose `consteval` feature detection is
incompatible with Apple Clang 21 in Xcode 26.4 and newer. The generated
Podfile's `post_install` narrowly disables that fmt path for Apple Clang 21+
while leaving older Xcode toolchains, including macOS 15 CI, unchanged. Remove
the compatibility block when the pinned React Native release carries fmt 11.1
or newer.

When a simulator has no camera device, the native screen explicitly offers a
clearly labelled **Use sandbox fixture** action. It uploads a deterministic
synthetic JPEG through the same signed slot/upload flow so token, extraction,
confirmation, and face decisions can still be verified; physical devices use
the camera path.

`process.env` is not inlined by React Native's default Babel preset. The
generator adds `babel-plugin-transform-inline-environment-variables` and passes
the token only to the build process; no token is written into checked-in files.

## Driving the journey

`.maestro/journey.yaml` walks the whole native flow — consent, both document
sides, extraction, confirmation, selfie liveness, decision — and then asserts
the JS event log against the contract's event names and payload keys. It is
the same flow on both platforms because the native screens use the same copy:

```sh
maestro test --env MAESTRO_APP_ID=com.veritasbridgehost .maestro/journey.yaml   # Android
maestro test --env MAESTRO_APP_ID=org.reactjs.native.example.VeritasBridgeHost .maestro/journey.yaml  # iOS
```

Record the run with the platform recorder (`adb shell screenrecord`,
`xcrun simctl io <udid> recordVideo`) while the flow drives the device. The
release gate does this automatically and uploads both the recording and the
final event-log screenshot as retained CI artifacts.

For the issue's sandbox evidence, record one complete Android emulator run and
one complete iOS Simulator run, then diff the screen's event log against
`sdks/README-contract.md`. If a required emulator/simulator is absent, report
the exact missing runtime in the PR instead of substituting a fake pass. CI
sets `VERITAS_SESSION_TOKEN` before running `npm run example:host` from
`sdks/react-native`; the generated native host lives at
`example/.generated/VeritasBridgeHost` and is not committed into this package.
