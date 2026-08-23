# React Native example host

This screen mounts `@veritas/react-native` and prints every Web-SDK-shaped
event as a line containing the event name and its exact payload keys. The
camera surfaces and `/j/*` calls are owned by the linked iOS/Android native
SDKs; this screen is deliberately not a second capture implementation.

Configure a sandbox session before launching:

```sh
export VERITAS_SESSION_TOKEN='<token from POST /v1/sessions>'
export VERITAS_BASE_URL='http://10.0.2.2:8000' # Android emulator
npx react-native run-android
```

For an iOS simulator use the host-reachable API URL and run
`npx react-native run-ios --simulator '<available device>'`. The native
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

For the issue's sandbox evidence, record one complete Android emulator run and
one complete iOS Simulator run, then diff the screen's event log against
`sdks/README-contract.md`. If a required emulator/simulator is absent, report
the exact missing runtime in the PR instead of substituting a fake pass.
