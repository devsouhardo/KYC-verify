#!/usr/bin/env bash
# The React Native capture e2e: the bridge driven end to end through a real host
# app, on a real Android/iOS runtime. It is the RN equivalent of
# sdks/scripts/android-e2e.sh, and like that one it cannot run on crabbox — a
# Maestro run needs a device or emulator, and the box has no /dev/kvm
# (CLAUDE.md → Mobile SDKs).
#
# It exists because `cbx.sh rn` proves the TypeScript bridge and the Kotlin
# module COMPILE, and nothing more. The flow the bridge actually promises —
# consent, both document sides, extraction, confirmation, selfie liveness,
# decision, and the JS event log the integrator subscribes to — was described in
# example/.maestro/journey.yaml and run by no script anywhere, which is how it
# rotted unnoticed.
#
#   ./sdks/scripts/rn-e2e.sh android      # a booted AVD or a plugged-in phone
#   ./sdks/scripts/rn-e2e.sh ios          # an iOS Simulator (macOS only)
#
# VERITAS_SESSION_TOKEN is required by the host generator itself: the example
# host takes a sandbox session token and refuses an API key, so a key cannot be
# baked into a demo app by accident. Mint one against a running stack:
#   curl -s -X POST http://localhost:8000/v1/sessions \
#     -H 'Authorization: Bearer vk_test_localdevlocaldevlocal000' \
#     -H 'Content-Type: application/json' \
#     -d '{"level":"lv_local","reference":"rn-e2e-challenge"}' | jq -r .url
# ...and take the part after /s/. Keep "challenge" in the reference: it is the
# sandbox fixture selector (services/api/app/pipeline.py) and it is what makes
# the selfie step issue a turn prompt, which this flow asserts.
set -euo pipefail
cd "$(dirname "$0")/../react-native"

PLATFORM="${1:-}"
case "$PLATFORM" in
  android) APP_ID="com.veritasbridgehost" ;;
  ios)     APP_ID="org.reactjs.native.example.VeritasBridgeHost" ;;
  *) echo "usage: $0 {android|ios}"; exit 1 ;;
esac

command -v maestro >/dev/null \
  || { echo "no maestro on PATH — https://maestro.mobile.dev (curl -Ls https://get.maestro.mobile.dev | bash)"; exit 1; }
: "${VERITAS_SESSION_TOKEN:?set VERITAS_SESSION_TOKEN to a sandbox session token (see the header)}"

if [ "$PLATFORM" = android ]; then
  command -v adb >/dev/null || { echo "no adb — set ANDROID_HOME and add platform-tools"; exit 1; }
  # A Maestro run against no device fails several minutes in with a timeout that
  # reads like a broken flow. Say the real reason now.
  adb devices | awk 'NR>1 && $2=="device"' | grep -q . \
    || { echo "no Android device or emulator attached — boot an AVD or plug in a phone"; exit 1; }
else
  [ "$(uname)" = Darwin ] || { echo "the iOS host needs macOS + Xcode — this is @nasifsafwan's leg"; exit 1; }
  xcrun simctl list devices booted | grep -q iPhone \
    || { echo "no booted iPhone simulator — open one in Xcode first"; exit 1; }
fi

# example-host.mjs starts Metro itself, detached from this process tree (a
# child of `npm run example:$PLATFORM` does not reliably survive that command
# returning in a non-interactive shell — no terminal for RN CLI to open one
# in), and leaves its pid at this path so it stays up for the maestro run
# below and gets cleaned up after, pass or fail, rather than leaking a stray
# Metro that answers stale/tokenless bundles to the next run.
METRO_PID_FILE="example/.generated/VeritasBridgeHost/.metro.pid"
cleanup() {
  # Capture the real exit status before the trap's own commands run and
  # overwrite $? — without this, a killed/failed maestro run reports PASS.
  local status=$?
  [ -f "$METRO_PID_FILE" ] && kill "$(cat "$METRO_PID_FILE")" 2>/dev/null
  exit "$status"
}
trap cleanup EXIT

# Generates the host, patches in the native modules, starts Metro, installs
# and launches the app.
echo "▸ building and launching the example host ($PLATFORM)…"
npm run "example:$PLATFORM"

echo "▸ maestro: the full sandbox journey + the JS event log"
maestro test --env "MAESTRO_APP_ID=$APP_ID" example/.maestro/journey.yaml

echo "rn-e2e PASS — the bridge drove a complete sandbox journey on $PLATFORM"
echo "paste this output into the PR (repo convention: mobile changes carry their run)"
