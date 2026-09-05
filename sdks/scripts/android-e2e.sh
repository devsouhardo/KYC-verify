#!/usr/bin/env bash
# The Android capture e2e: the instrumented suite on a real Android runtime.
# It is the mobile equivalent of e2e/run.sh — real CameraX, real JPEG encode,
# real signed PUT — and it is the one gate that cannot run on crabbox, because
# the box has no /dev/kvm and therefore no emulator (CLAUDE.md → Mobile SDKs).
#
#   ./sdks/scripts/android-e2e.sh
#       Against the in-process fake /j/…. Needs a device or emulator, nothing else.
#
#   API_URL=http://10.0.2.2:8000 GCS_URL=http://10.0.2.2:4588 ./sdks/scripts/android-e2e.sh
#       Against a running stack (scripts/dev-local.sh up full). 10.0.2.2 is the
#       emulator's route to the host; a physical device needs your LAN IP.
#       With GCS_URL the test reads the uploaded object back out of the bucket,
#       so "the bytes landed" is asserted rather than assumed.
#
#   ./sdks/scripts/android-e2e.sh --testlab
#       Builds the test APK and runs it on Firebase Test Lab — real devices in
#       the same GCP project. Billed per device-minute. Point it at the
#       deployed API with API_URL; Test Lab devices cannot reach your laptop.
set -euo pipefail
cd "$(dirname "$0")/../android"

export ANDROID_HOME="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Android/Sdk}}"
[ -d "$ANDROID_HOME" ] || { echo "no Android SDK at $ANDROID_HOME — set ANDROID_HOME"; exit 1; }

# Runner args the suite reads (see the class docs in src/androidTest). Absent
# ones make it fall back to the in-process fake, which is a real run, just a
# narrower one — so say which mode this is rather than letting it be a guess.
ARGS=()
[ -n "${API_URL:-}" ] && ARGS+=("-Pandroid.testInstrumentationRunnerArguments.apiUrl=$API_URL")
[ -n "${TEST_KEY:-}" ] && ARGS+=("-Pandroid.testInstrumentationRunnerArguments.apiKey=$TEST_KEY")
[ -n "${GCS_URL:-}" ] && ARGS+=("-Pandroid.testInstrumentationRunnerArguments.gcsUrl=$GCS_URL")
if [ -n "${API_URL:-}" ]; then
  echo "▸ mode: against the stack at $API_URL${GCS_URL:+ (bucket read-back via $GCS_URL)}"
else
  echo "▸ mode: in-process fake /j/… — set API_URL to drive a real stack"
fi

if [ "${1:-}" = "--testlab" ]; then
  ./gradlew assembleDebugAndroidTest --console=plain
  APK=build/outputs/apk/androidTest/debug/veritas-sdk-debug-androidTest.apk
  [ -f "$APK" ] || { echo "test APK not built at $APK"; exit 1; }
  # A library module's androidTest APK is self-instrumenting (its targetPackage
  # is its own package), so it is both the app under test and the test.
  ENVVARS=""
  [ -n "${API_URL:-}" ] && ENVVARS="apiUrl=$API_URL"
  [ -n "${TEST_KEY:-}" ] && ENVVARS="${ENVVARS:+$ENVVARS,}apiKey=$TEST_KEY"
  exec gcloud firebase test android run \
    --type instrumentation --app "$APK" --test "$APK" \
    --device "model=${TESTLAB_MODEL:-MediumPhone.arm},version=${TESTLAB_API:-33},locale=en,orientation=portrait" \
    ${ENVVARS:+--environment-variables "$ENVVARS"} \
    --timeout 10m
fi

DEVICES=$("$ANDROID_HOME/platform-tools/adb" devices | awk 'NR>1 && $2=="device"' | wc -l)
[ "$DEVICES" -ge 1 ] || {
  echo "no device or emulator attached (adb devices is empty)."
  echo "Start an AVD, plug in a phone, or use --testlab. This gate cannot run on crabbox: no /dev/kvm."
  exit 1
}

# `${ARGS[@]+"${ARGS[@]}"}`, not `"${ARGS[@]}"`: this only ever runs on Nasif's
# Mac, macOS still ships bash 3.2, and there expanding an EMPTY array under
# `set -u` is an unbound-variable abort. The documented default invocation
# (no API_URL/TEST_KEY/GCS_URL) is exactly the one that leaves ARGS empty, so
# the gate died before gradle started on its most common call.
./gradlew connectedDebugAndroidTest --console=plain ${ARGS[@]+"${ARGS[@]}"}

# The overlay tests render the applicant-facing guides to PNG — the UI proof,
# the same role e2e/artifacts/gui-*.png plays for the web journey. They write
# to UTP's additionalTestOutputDir (see EdgeGuideOverlayTest), not app-private
# storage: AGP 8.7 uninstalls the self-instrumenting test APK immediately after
# the run (`uninstall_after_test: true`, not a settable flag), which wipes
# app-private storage — cacheDir included — before an `adb pull` from here
# would ever run. additionalTestOutputDir is UTP's own path for exactly this,
# and AGP copies it back to the host itself, before that uninstall, landing at
# connected_android_test_additional_output/debugAndroidTest/connected/<device>/.
OUT="$(cd ../.. && pwd)/e2e/artifacts/android"
SRC="build/outputs/connected_android_test_additional_output/debugAndroidTest/connected"
# Wipe first, then assert: e2e/artifacts/android is never cleaned, so checking a
# non-empty directory would pass on a previous run's PNGs.
rm -rf "$OUT"; mkdir -p "$OUT"
find "$SRC" -name '*.png' -exec cp {} "$OUT" \; 2>/dev/null
find "$OUT" -name '*.png' -print -quit | grep -q . || {
  echo "FAIL: no guide PNGs in $SRC — the overlay tests didn't write their UI proof."
  exit 1
}
echo "✓ capture guides pulled to e2e/artifacts/android/ — LOOK at them before shipping UI changes"
echo "android-e2e OK"
