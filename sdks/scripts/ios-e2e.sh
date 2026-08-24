#!/usr/bin/env bash
# The iOS gate. Everything Apple needs a Mac, so this is the script Nasif
# (github.com/nasifsafwan) runs — see CLAUDE.md → Mobile SDKs.
#
#   ./sdks/scripts/ios-e2e.sh            # swift test + an iOS Simulator build/test
#   ./sdks/scripts/ios-e2e.sh --device   # ... on the attached iPhone instead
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
echo "▸ swift build && swift test"
swift build
swift test

# 2. The iOS build. Nothing else checks this: CI compiles the package for Linux,
#    so a symbol that exists only on macOS would sail through and break on the
#    first device build.
if [ "${1:-}" = "--device" ]; then
  UDID=$(xcrun xctrace list devices 2>/dev/null | awk '/^[^(]+\([0-9.]+\) \([0-9A-F-]+\)$/ {print $NF}' | tr -d '()' | head -1)
  [ -n "$UDID" ] || { echo "no iPhone attached — plug one in and trust this Mac"; exit 1; }
  DEST="platform=iOS,id=$UDID"
  echo "▸ device: $UDID"
else
  SIM=$(xcrun simctl list devices available | grep -o 'iPhone [0-9][^(]*' | head -1 | sed 's/ *$//')
  [ -n "$SIM" ] || { echo "no available iPhone simulator — add one in Xcode"; exit 1; }
  DEST="platform=iOS Simulator,name=$SIM"
  echo "▸ simulator: $SIM (no camera here — capture needs --device)"
fi

xcodebuild test -scheme VeritasSDK -destination "$DEST" | tail -20

echo "ios-e2e OK — paste this output into the PR (repo convention: mobile changes carry their run)"
