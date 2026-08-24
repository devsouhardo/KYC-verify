# React Native example host

This screen mounts `@veritas/react-native` and prints every Web-SDK-shaped
event as a line containing the event name and its exact payload keys. It opts
into the native coordinator, which walks consent, document front/back capture,
extraction, confirmation, selfie liveness, and the final decision using the
linked iOS/Android SDKs; the screen is not a second capture implementation.

Configure a sandbox session before launching:

```sh
export VERITAS_SESSION_TOKEN='<token from POST /v1/sessions>'
export VERITAS_BASE_URL='http://10.0.2.2:8000' # Android emulator
cd sdks/react-native
npm run example:host
cd example/.generated/VeritasBridgeHost
npx react-native run-android
```

For an iOS simulator use the host-reachable API URL and run
`npx react-native run-ios --simulator '<available device>'` from
`example/.generated/VeritasBridgeHost`. The native
module must be linked as `VeritasNative` and the host app must link
`sdks/ios`/`sdks/android` as described in the package README. For a
repository-local generated host, add the local SwiftPM wrapper before
installing pods:

```ruby
pod 'VeritasSDK', :path => '/path/to/veritas-serverless/sdks/react-native/example'
```

The repository-local wrapper podspec uses the `sdks/ios` source files through
its local `Sources/VeritasSDK` view; no SwiftPM package needs to be added to
the host's Xcode project.

When a simulator has no camera device, the native screen explicitly offers a
local sandbox JPEG fixture so the token/upload/extract/confirm/face protocol can
still be verified; physical devices use the camera capture path.

`process.env` is not inlined by React Native's default Babel preset, so a
generated host either hardcodes the token for a sandbox run or adds
`babel-plugin-transform-inline-environment-variables` to its Babel config.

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
