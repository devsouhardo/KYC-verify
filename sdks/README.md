# Veritas mobile SDKs

Native KYC capture for iOS, Android, and React Native. One shared contract —
[README-contract.md](README-contract.md) — three packages built against it.
DEVIATIONS.md settled this as full native capture rather than a webview
wrapper (G8); each SDK drives `/j/*` directly and owns its own camera UI.

## Workspace layout

| Package | Path | What it is |
|---|---|---|
| iOS | `ios/` | Swift Package (`VeritasSDK`). Capture (AVFoundation) lands in G8.4/G8.5 |
| Android | `android/` | Android library (`com.veritas:veritas-sdk`) — CameraX document capture with the edge guide and the quality gate ([README](android/README.md)). Selfie/liveness lands in G8.3 |
| React Native | `react-native/` | `@veritas/react-native` — bridges the two native modules above; no capture UI of its own. Lands in G8.6 |

iOS and React Native are thin scaffolds today: the session token and the event
contract, nothing else. Android ships document capture; selfie capture and
liveness land in the platform-specific issues above.

## Versioning

Each package is versioned and released **independently** — semver
(`MAJOR.MINOR.PATCH`), starting at `0.1.0` since none has shipped capture
yet. A breaking change to one platform's public API bumps only that
package's major version, not the others'.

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
