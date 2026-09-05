#!/usr/bin/env bash
set -euo pipefail

# Reproducible G8.7 device path. The SDK library has no host activity of its
# own, so VERITAS_ANDROID_PACKAGE must name the sample/customer host used for
# the process kill/relaunch portion and VERITAS_CAPTURE_COMMAND must drive one
# capture while offline. The host must append the terminal result delivered by
# OfflineUploadQueue.awaitDecision to VERITAS_DECISION_FILE after reconnect;
# this script asserts that callback's completed status rather than asking an
# operator to inspect logs. The instrumentation test still proves queue
# persistence and expiry on a real Android runtime without faking a network
# response.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../android" && pwd)"
ADB_BIN="${ADB:-adb}"
AVD_SERIAL="${ANDROID_SERIAL:-emulator-5554}"
HOST_PACKAGE="${VERITAS_ANDROID_PACKAGE:-}"
DECISION_FILE="${VERITAS_DECISION_FILE:-files/veritas-events.log}"
CAPTURE_COMMAND="${VERITAS_CAPTURE_COMMAND:-}"

if [[ -z "${ANDROID_HOME:-}" && "$ADB_BIN" == */platform-tools/adb ]]; then
  export ANDROID_HOME="$(cd "$(dirname "$ADB_BIN")/.." && pwd)"
  export ANDROID_SDK_ROOT="$ANDROID_HOME"
fi

if ! command -v "$ADB_BIN" >/dev/null 2>&1; then
  echo "offline queue device test requires adb; no device check was run" >&2
  exit 2
fi

"$ADB_BIN" -s "$AVD_SERIAL" wait-for-device

echo "Running durable queue + expiry instrumentation on $AVD_SERIAL"
(
  cd "$ROOT_DIR"
  ./gradlew connectedDebugAndroidTest \
    -Pandroid.testInstrumentationRunnerArguments.class=com.veritas.sdk.OfflineUploadQueueInstrumentedTest
)

if [[ -z "$HOST_PACKAGE" ]]; then
  echo "Instrumentation passed. Set VERITAS_ANDROID_PACKAGE to run host kill/relaunch steps." >&2
  exit 0
fi

if [[ -z "$CAPTURE_COMMAND" ]]; then
  echo "VERITAS_CAPTURE_COMMAND is required for the full host path; it must drive one capture while offline" >&2
  exit 2
fi

echo "Applying offline capture profile"
"$ADB_BIN" -s "$AVD_SERIAL" shell svc wifi disable
"$ADB_BIN" -s "$AVD_SERIAL" shell svc data disable
"$ADB_BIN" -s "$AVD_SERIAL" shell settings put global airplane_mode_on 1
if ! "$ADB_BIN" -s "$AVD_SERIAL" shell am broadcast -a android.intent.action.AIRPLANE_MODE --ez state true >/dev/null 2>&1; then
  echo "AIRPLANE_MODE broadcast is protected on this emulator; settings + svc controls remain active" >&2
fi

echo "Driving host capture while offline"
sh -c "$CAPTURE_COMMAND"

echo "Force-stopping and relaunching $HOST_PACKAGE while offline"
"$ADB_BIN" -s "$AVD_SERIAL" shell am force-stop "$HOST_PACKAGE"
"$ADB_BIN" -s "$AVD_SERIAL" shell monkey -p "$HOST_PACKAGE" 1 >/dev/null

echo "Applying 2G profile before reconnect"
"$ADB_BIN" -s "$AVD_SERIAL" emu network speed gsm
"$ADB_BIN" -s "$AVD_SERIAL" emu network delay gprs

echo "Reconnecting; WorkManager delivers the persisted JPEG and the host resumes its persisted decision continuation"
"$ADB_BIN" -s "$AVD_SERIAL" shell settings put global airplane_mode_on 0
if ! "$ADB_BIN" -s "$AVD_SERIAL" shell am broadcast -a android.intent.action.AIRPLANE_MODE --ez state false >/dev/null 2>&1; then
  echo "AIRPLANE_MODE broadcast is protected on this emulator; settings + svc controls remain active" >&2
fi
"$ADB_BIN" -s "$AVD_SERIAL" shell svc wifi enable
"$ADB_BIN" -s "$AVD_SERIAL" shell svc data enable

echo "Asserting the relaunched host's async completion callback recorded a terminal completed event"
for _ in $(seq 1 60); do
  if "$ADB_BIN" -s "$AVD_SERIAL" shell run-as "$HOST_PACKAGE" sh -c "test -f '$DECISION_FILE'" >/dev/null 2>&1; then
    EVENTS="$("$ADB_BIN" -s "$AVD_SERIAL" shell run-as "$HOST_PACKAGE" cat "$DECISION_FILE" 2>/dev/null || true)"
    if grep -Eq 'completed.*(approved|review|declined|expired)|status[=:](approved|review|declined|expired)' <<<"$EVENTS"; then
      echo "Decision assertion passed: terminal completed status recorded by the host callback."
      exit 0
    fi
  fi
  sleep 1
done
echo "Decision assertion failed: $HOST_PACKAGE did not record a terminal completed status in $DECISION_FILE" >&2
exit 1
