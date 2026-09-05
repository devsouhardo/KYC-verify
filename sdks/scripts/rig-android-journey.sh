#!/usr/bin/env bash
# The Android half of the device rig (sdk-device-rig.yml), as a file because
# reactivecircus/android-emulator-runner runs its `script:` under /bin/sh,
# which has no `pipefail` — the first remote run died on line one.
set -euo pipefail
mkdir -p "$RUNNER_TEMP/veritas-device-rig/android"
adb install -r "$GITHUB_WORKSPACE/sdks/react-native/example/.generated/VeritasBridgeHost/android/app/build/outputs/apk/debug/app-debug.apk"
# `react-native run-android` normally creates this tunnel. This
# gate installs the APK directly, so wire the Debug app to Metro
# explicitly after the emulator is online.
adb reverse tcp:8081 tcp:8081
# The runtime camera prompt is a system dialog that sits over Consent and
# hides it from Maestro's hierarchy (the iOS leg had the same). Grant it the
# way a device that already answered would have.
adb shell pm grant com.veritasbridgehost android.permission.CAMERA
adb shell screenrecord --bit-rate 8000000 /sdcard/veritas-device-rig.mp4 \
  >"$RUNNER_TEMP/veritas-device-rig/android/screenrecord.log" 2>&1 &
RECORD_PID=$!
finish_recording() {
  kill "$RECORD_PID" 2>/dev/null || true
  adb pull /sdcard/veritas-device-rig.mp4 \
    "$RUNNER_TEMP/veritas-device-rig/android/journey.mp4" >/dev/null 2>&1 || true
  adb exec-out screencap -p \
    >"$RUNNER_TEMP/veritas-device-rig/android/event-log.png" || true
}
trap finish_recording EXIT
export MAESTRO_VERSION=2.8.0
# -L: the installer URL redirects now; without it curl hands bash the
# words "Redirecting..." and the job dies with exit 127.
curl --fail --silent --show-error --location \
  https://get.maestro.mobile.dev | bash
export PATH="$HOME/.maestro/bin:$PATH"
maestro test \
  --env MAESTRO_APP_ID=com.veritasbridgehost \
  "$GITHUB_WORKSPACE/sdks/react-native/example/.maestro/journey.yaml" \
  2>&1 | tee "$RUNNER_TEMP/veritas-device-rig/android/maestro.log"
