#!/usr/bin/env bash
# The iOS gate. Everything Apple needs a Mac, so this is the script Nasif
# (github.com/nasifsafwan) runs — see CLAUDE.md → Mobile SDKs.
#
#   ./sdks/scripts/ios-e2e.sh            # swift test + an iOS Simulator build/test
#   ./sdks/scripts/ios-e2e.sh --device   # ... on the attached iPhone instead
#
#   VERITAS_IOS_API_URL=http://127.0.0.1:8000 ./sdks/scripts/ios-e2e.sh
#       ... including the one test that drives a real /j end to end, against a
#       running stack (scripts/dev-local.sh up full). Without it that test skips.
#
# Why the Simulator is not the whole gate: it has no camera, so the capture
# path (G8.4/G8.5) can only be exercised on real hardware with --device.
# Machine setup lives in CONTRIBUTING.md → iOS/macOS SDK verification.
set -euo pipefail
cd "$(dirname "$0")/../ios"

[ "$(uname -s)" = Darwin ] || {
  echo "iOS builds need macOS and Xcode. The ubuntu CI job is green because every"
  echo "Apple framework here is behind #if canImport(…) — Linux compiles the"
  echo "capture out, so this script on a Mac is what actually builds it."
  echo "Hand it to @nasifsafwan."
  exit 1
}
command -v xcodebuild >/dev/null || { echo "no xcodebuild — install Xcode (not just the CLI tools)"; exit 1; }

# 1. The host-platform build and unit tests: exactly what CI runs, so a failure
#    here is a failure there too.
# The one test that speaks to a real `/j` opts in by env and skips otherwise. It
# used to default to 127.0.0.1:8000 and hard-fail on a clean Mac — this gate went
# red for a reason unrelated to the diff, which is how a gate teaches people to
# skip it. Say which mode this run is in rather than letting the skip be silent.
# Only step 1 can carry it: `swift test` inherits this shell's environment, the
# Simulator test process does not.
if [ -n "${VERITAS_IOS_API_URL:-}" ]; then
  LIVE="ran against $VERITAS_IOS_API_URL"
else
  LIVE="SKIPPED — set VERITAS_IOS_API_URL=http://127.0.0.1:8000 with a stack up to include it"
fi
echo "▸ swift build && swift test  (live /j leg: $LIVE)"
swift build
swift test

# 2. The iOS build. Nothing else checks this: CI compiles the package for Linux,
#    so a symbol that exists only on macOS would sail through and break on the
#    first device build.
#
# The SPM package's own test target runs "tool-hosted" — fine on macOS and the
# Simulator, but Xcode refuses tool-hosted XCTest on a physical device outright
# ("Tool-hosted testing is unavailable on device destinations"). DeviceHost/ is
# a thin xcodegen-generated app host (project.yml) whose test target points at
# this same Tests/VeritasSDKTests/VeritasSDKTests.swift file and depends on the
# VeritasSDK package locally — one source of truth, two ways to run it. It
# needs a Development Team (Xcode → Settings → Accounts; a free Personal Team
# is enough) and, the first time, trusting the Developer App certificate on the
# device itself (Settings → General → VPN & Device Management).
if [ "${1:-}" = "--device" ]; then
  UDID=$(xcrun xctrace list devices 2>/dev/null | awk '/^[^(]+\([0-9.]+\) \([0-9A-F-]+\)$/ {print $NF}' | tr -d '()' | head -1)
  [ -n "$UDID" ] || { echo "no iPhone attached — plug one in and trust this Mac"; exit 1; }
  DEST="platform=iOS,id=$UDID"
  echo "▸ device: $UDID"
  (cd DeviceHost && xcodegen generate >/dev/null && xcodebuild test \
    -project VeritasSDKDeviceHost.xcodeproj -scheme VeritasSDKDeviceHost \
    -destination "$DEST" -allowProvisioningUpdates) | tail -20
else
  SIM=$(xcrun simctl list devices available | grep -o 'iPhone [0-9][^(]*' | head -1 | sed 's/ *$//')
  [ -n "$SIM" ] || { echo "no available iPhone simulator — add one in Xcode"; exit 1; }
  DEST="platform=iOS Simulator,name=$SIM"
  echo "▸ simulator: $SIM (no camera here — capture needs --device)"
  xcodebuild test -scheme VeritasSDK -destination "$DEST" | tail -20
fi

if [ -n "${VERITAS_IOS_API_URL:-}" ]; then
  echo "ios-e2e PASS — ran: swift build, swift test (live /j against $VERITAS_IOS_API_URL), xcodebuild test"
else
  echo "ios-e2e PASS — ran: swift build, swift test, xcodebuild test"
  echo "ios-e2e: 1 leg NOT run: live /j (set VERITAS_IOS_API_URL=http://127.0.0.1:8000 with a stack up)"
fi
echo "paste this output into the PR (repo convention: mobile changes carry their run)"
