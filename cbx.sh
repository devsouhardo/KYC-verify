#!/usr/bin/env bash
#
# cbx.sh — run veritas's heavy work (compose full stack, tests, e2e) on the
# shared static Hetzner box via crabbox. See "Crabbox" in CLAUDE.md.
#
#   bash cbx.sh up   <name>            # sync + setup.sh on the box → STACK READY
#   bash cbx.sh test <name>            # scripts/check.sh on the box (api+face pytest, frontend tests+bundle)
#   bash cbx.sh sql  <name>            # scripts/sql-gate.sh: alembic up/down/up + SQLStore tests
#   bash cbx.sh security <name>        # scripts/security-check.sh: CI's security job (pip-audit, npm audit, trivy)
#   bash cbx.sh load <name>            # e2e/load: k6 soak against the quick API (RATE req/s, DURATION)
#   bash cbx.sh face <name>            # e2e/face-service.sh against the running face container
#   bash cbx.sh android <name>         # sdks/android: gradlew build + assembleDebugAndroidTest
#   bash cbx.sh apk  <name>            # sdks/android: the Firebase Test Lab artifact
#   bash cbx.sh ios  <name>            # sdks/ios: swift build+test on Linux, in Docker (the CI half)
#   bash cbx.sh rn   <name>            # sdks/react-native: TS build+test+typecheck, pack, contract, Kotlin bridge
#   bash cbx.sh contract <name>        # the shared event contract + the RN package guard
#   bash cbx.sh tf   <name>            # infra/check.sh: terraform fmt/validate + trivy (required)
#   bash cbx.sh spec <name> [project]  # e2e/specs: journey | journey-blur | journey-selfie | web-sdk | dashboard
#   bash cbx.sh quick <name>           # quick in-memory stack on :8001/:8089 (what dashboard specs need)
#   bash cbx.sh e2e  <name>            # e2e/run.sh on the box against the running stack
#   bash cbx.sh gate <name>            # every surface the box can gate, in one run (see below)
#   bash cbx.sh logs <name>            # tail setup/GUI logs
#   bash cbx.sh tunnel <name> &        # localhost:8000/:8088 → box (use YOUR browser)
#   bash cbx.sh pw   <name> -- <args>  # playwright-cli IN the box workdir
#   bash cbx.sh get  <name> <remote> <local>   # pull a file (screenshot etc.) off the box
#   bash cbx.sh down <name>            # stop THIS repo's stack; box + files persist
set -euo pipefail

# ── project config ──────────────────────────────────────────────────────────
API_PORT=8000                        # compose host ports are fixed in docker-compose.yml
GUI_PORT=8088
GCS_PORT=4588                        # floci-gcp; the browser PUTs its captures straight at it
FACE_PORT=8100                       # the face container, direct (docker-compose.yml)
QUICK_API_PORT=8001                  # quick mode runs beside compose, never instead of it
QUICK_GUI_PORT=8089
TUNNEL_PORTS="8000:localhost:8000 8088:localhost:8088 4588:localhost:4588 8001:localhost:8001 8089:localhost:8089"
TEST_KEY=vk_test_localdevlocaldevlocal000   # seeded by VERITAS_SEED=1 (services/api/app/main.py)
# ── static box constants (box identity lives in ~/.config/crabbox/config.yaml) ─
SSH_ALIAS=crabbox                    # ~/.ssh/config alias → crabbox@46.62.232.186
export CRABBOX_STATIC_HOST=46.62.232.186   # explicit approval of the credential destination
REPO="$(basename "$(pwd)")"
BOX_DIR="work/static_46-62-232-186/${REPO}" # repo workdir, relative to the box $HOME
# ────────────────────────────────────────────────────────────────────────────

CMD="${1:-}"; NAME="${2:-demo}"

case "$CMD" in
up)
  echo "▸ sync + setup on the box (synchronous — first face-image build takes minutes)…"
  crabbox run -- bash -c "set -o pipefail; bash setup.sh 2>&1 | tee /tmp/setup-${REPO}.log" \
    && echo "✓ STACK READY — on the box: API localhost:${API_PORT}, GUI localhost:${GUI_PORT}" \
    || { echo "✗ setup failed (tail of log):"; ssh "$SSH_ALIAS" "tail -15 /tmp/setup-${REPO}.log"; exit 1; }
  ;;

test)   crabbox run -- ./scripts/check.sh ;;

# The migration gate, which lived only in GitHub Actions: alembic up/down/up on
# a throwaway Postgres, then the 22 SQLStore integration tests that skip
# themselves whenever no DSN is set (and did, in every local run).
sql)    crabbox run -- ./scripts/sql-gate.sh ;;

# The one gate that actually talks to services/face. Everything else passes
# with the container stopped — `_doc_quality` and `_tamper_signals` fail open
# by design, so the whole e2e suite went green on a dead face service.
face)   crabbox run -- bash -c \
          "FACE_URL=http://localhost:${FACE_PORT} GCS_URL=http://localhost:${GCS_PORT} ./e2e/face-service.sh" ;;

# Compile → AAR → JVM unit tests → lint. The box carries the Android SDK at
# ~/Android/Sdk; Gradle comes from the checked-in wrapper, so nothing to
# install. Instrumented tests are NOT here: no /dev/kvm on the box means no
# emulator — they stay a local device gate (CLAUDE.md → Mobile SDKs).
# `build` alone never compiles src/androidTest — it only builds that source
# set's lint model — so all 628 lines of instrumented tests could fail to
# compile and every gate stayed green. assembleDebugAndroidTest compiles them
# (23s warm). Running them still needs a device; compiling them does not.
# VERITAS_ANDROID_API_URL points LiveJourneyTest at compose: it is the only
# Android test scored by the real /j rather than by FakeJourney, which this repo
# also wrote — so it is the only one that notices a field or status rename in
# services/api. Nothing in it needs a device (JourneyClient is java.net.URL, and
# LivenessCapture.run is the camera-free seam), which is what lets it run here.
# Needs `up`. Its iOS twin is in the ios) arm.
android) crabbox run -- bash -c 'set -e; cd sdks/android && export ANDROID_HOME=$HOME/Android/Sdk \
          VERITAS_ANDROID_API_URL=http://localhost:'"${API_PORT}"' VERITAS_ANDROID_API_KEY='"${TEST_KEY}"' \
          && ./gradlew build --console=plain && ./gradlew assembleDebugAndroidTest --console=plain' ;;

# The one thing the box CAN do for the instrumented suite: build its APK. It is
# self-instrumenting, so it is both --app and --test to Firebase Test Lab.
# Running it still needs a device; the box has no /dev/kvm.
apk)    crabbox run -- bash -c 'cd sdks/android && ANDROID_HOME=$HOME/Android/Sdk ./gradlew assembleDebugAndroidTest --console=plain \
          && ls -la build/outputs/apk/androidTest/debug/*.apk' ;;

# The contract check rides along: the verify skill pairs Contract with npm test
# for an RN diff, and an agent that ran only this target used to skip the one
# gate that catches an event rename across the four SDKs.
# example:check is the only thing asserting example/Sources/VeritasSDK is still
# symlinks into sdks/ios — check-rn-package.py scans only package.json's `files`
# and example/ is deliberately not in it, so a materialized link broke nothing
# until someone ran `pod install` on a Mac.
# The gradle leg compiles the bridge's Kotlin half. Those sources are normally
# built only inside a generated RN host app, and that host is never committed —
# so a syntax error in 908 lines of Kotlin + 66 of androidTest shipped past every
# gate. sdks/android's checked-in wrapper drives the standalone settings.gradle
# beside the module; assembleDebugAndroidTest is what compiles
# CaptureReplayIntentTest.kt (same reason as `android` above). The Swift half
# stays Mac-only — nothing on Linux compiles it.
rn)     crabbox run -- bash -c 'set -e; cd sdks/react-native && npm ci --no-audit --no-fund && npm run build && npm test \
          && npm run example:typecheck && npm run example:check && cd ../.. \
          && python3 sdks/scripts/check-rn-package.py \
          && python3 sdks/scripts/check-event-contract.py \
          && cd sdks/android && ANDROID_HOME=$HOME/Android/Sdk \
             ./gradlew -p ../react-native/android assembleDebug assembleDebugAndroidTest --console=plain' ;;

# The cross-SDK gates on their own, for a diff that touches the contract but no
# single SDK (sdks/README-contract.md, frontend/public/veritas.js, docs/integration.html).
contract) crabbox run -- bash -c 'set -e; python3 sdks/scripts/check-event-contract.py \
          && python3 sdks/scripts/check-rn-package.py' ;;

# REQUIRE_TRIVY: infra/check.sh skips the policy scan and still prints PASS
# when trivy is absent, and two docs describe this target as running it. The
# box has trivy, so a skip here means the box changed, not that the scan is
# optional.
tf)     crabbox run -- bash -c 'REQUIRE_TRIVY=1 ./infra/check.sh' ;;

# Browser e2e against the stack that is already up. Deliberately DOES sync:
# specs change constantly, and a run of yesterday's spec against today's code
# is the most misleading green there is. Syncing cannot disturb the stack —
# the API is a built image and frontend/dist is a sync exclude.
# Pass a project: journey | journey-blur | journey-selfie | web-sdk need `up`,
# dashboard needs `quick`. No project runs them all, which needs both stacks up.
spec)   PROJECT="${3:-}"
        case "$PROJECT" in
          dashboard) SPEC_API=$QUICK_API_PORT; SPEC_GUI=$QUICK_GUI_PORT ;;
          *)         SPEC_API=$API_PORT;       SPEC_GUI=$GUI_PORT ;;
        esac
        # set -e matters here: without it a failed fixture build fell through into
        # the Playwright run, and journey-blur then passed for the wrong reason —
        # Chromium substitutes its own fake device for a missing
        # --use-file-for-fake-video-capture file, and the quality gate rejects
        # that too, which is the spec's only assertion.
        # `up` builds images and the GUI but never a venv, and the venv is a sync
        # exclude — so on a fresh box workdir the fixture build had no python.
        crabbox run -- bash -c \
          "set -e; \
           [ -x .venv/bin/python ] || ./scripts/setup.sh; \
           cd e2e && { [ -d node_modules ] || npm ci --no-audit --no-fund; }; \
           npx playwright install --with-deps chromium >/dev/null 2>&1 || npx playwright install chromium; \
           [ -f fixtures/camera/bd_nid_smart-front-clean.y4m ] \
             || ../.venv/bin/python fixtures/make-camera-feed.py --tier clean --index 00; \
           [ -f fixtures/camera/bd_nid_smart-front-defocus8.y4m ] \
             || ../.venv/bin/python fixtures/make-camera-feed.py --tier clean --index 00 --blur 8; \
           API_URL=http://localhost:${SPEC_API} GUI_URL=http://localhost:${SPEC_GUI} \
           GCS_URL=http://localhost:${GCS_PORT} CI=1 \
           npx playwright test ${PROJECT:+--project=$PROJECT}" ;;

# The soak (G12.2): k6 from its image, against the quick API (in-memory —
# the state machine and the store under load, no Gemini). RATE/DURATION
# override the 100/s × 10 min profile; e2e/load/README.md has the budget.
load)   crabbox run -- bash -c \
          "mkdir -p e2e/artifacts && chmod 777 e2e/artifacts && docker run --rm --network host -w /load \
             -v \$PWD/e2e/load:/load -v \$PWD/e2e/artifacts:/load/artifacts \
             -e API_URL=http://localhost:${QUICK_API_PORT} -e RATE=${RATE:-100} -e DURATION=${DURATION:-10m} \
             grafana/k6:1.3.0 run /load/journey.js" ;;

# Quick mode (VERITAS_LOCAL=1) on its own ports, so it can sit beside compose.
# The dashboard specs need it: _dashboard_auth only trusts X-Dev-Customer here.
quick)  crabbox run -- bash -c "QUICK_API_PORT=${QUICK_API_PORT} QUICK_GUI_PORT=${QUICK_GUI_PORT} ./scripts/quick-box.sh" ;;

# There is no macOS on the box and no way to put one there — but there is
# Docker, and swift on Linux compiles this package. That is the same half CI
# compiles, and it is not nothing: JourneyClient, OfflineUploadQueue and the
# quality thresholds are ~1200 lines of pure Foundation that had no runnable
# gate anywhere before a push. Run that half here; name the half it cannot
# reach rather than refusing the whole surface.
# First run pulls the ~1.5 GB swift image; .build stays out of the sync.
# --network host + VERITAS_IOS_API_URL: testLivenessFlowAgainstDevLocalReaches-
# Decision is the only test that speaks the real /j contract instead of the
# hand-written FakeJourneyServer, and nothing in its body needs iOS. Without
# these two flags it XCTSkips itself, and the one gate that would catch a /j
# field or status rename breaking the iOS SDK runs nowhere. Needs `up`.
ios)    crabbox run -- bash -c \
          'docker run --rm --network host -e VERITAS_IOS_API_URL=http://localhost:'"${API_PORT}"' \
             -v "$PWD/sdks/ios":/pkg -w /pkg swift:6.1-jammy swift test' \
        && cat <<'EOT'

⚠ Linux only — every Apple framework in this package is behind #if canImport,
  so AVFoundation capture, the UIKit/SwiftUI overlays and BackgroundTasks were
  compiled OUT of the run above. A symbol that exists only on a Mac still
  passes here, and 2 tests skip themselves for the same reason.
  The full gate is ./sdks/scripts/ios-e2e.sh on @nasifsafwan's Mac, and
  --device is the only thing that ever touches a camera (the Simulator has none).
EOT
        ;;

# Syncs first, for the same reason `spec` does: running the previous version of
# a test script against the current stack reports on neither.
# The venv guard is spec)'s, for the same reason: `up` never builds one and it
# is a sync exclude, so on a fresh box workdir api-only.sh fell back to the
# box's system python3, which has no cryptography — and under E2E_REQUIRE_ALL
# that is a hard fail on the report-signature leg, not a skip.
e2e)    crabbox run -- bash -c \
          "set -e; \
           [ -x .venv/bin/python ] || ./scripts/setup.sh; \
           cd e2e && { [ -d node_modules ] || npm ci --no-audit --no-fund; }; \
           npx playwright install --with-deps chromium >/dev/null 2>&1 || npx playwright install chromium; \
           cd ..; export PATH=\"\$PWD/e2e/node_modules/.bin:\$PATH\"; \
           API_URL=http://localhost:${API_PORT} TEST_KEY=${TEST_KEY} GUI_URL=http://localhost:${GUI_PORT} \
           GCS_URL=http://localhost:${GCS_PORT} FACE_URL=http://localhost:${FACE_PORT} \
           E2E_REQUIRE_ALL=1 ./e2e/run.sh" ;;

# Every surface the box can gate, cheapest first, stopping at the first red.
# This is the answer to "did I miss a service?" — the list is the repo's
# services, and everything it does NOT run is named at the end rather than
# quietly absent. It boots its own prerequisites: both are idempotent and cheap
# warm (setup.sh and quick-box.sh each check before acting), and merely
# printing "needs `up`" turned a forgotten prerequisite into a red gate six legs
# and many minutes in that read like broken code, not a missing stack.
gate)
  echo "▸ gate: every surface the box can reach. Boots \`up\` + \`quick\` first (both idempotent)."
  echo; echo '══════ venv (quick, sql and every python leg reach for it; up never builds one)'
  crabbox run -- bash -c '[ -x .venv/bin/python ] || ./scripts/setup.sh' \
    || { echo "✗ gate FAILED at: venv"; exit 1; }
  for pre in up quick; do
    echo; echo "══════ cbx.sh $pre $NAME"
    bash "$0" "$pre" "$NAME" || { echo "✗ gate FAILED at: $pre"; exit 1; }
  done
  for t in contract tf test security sql face e2e rn ios android; do
    echo; echo "══════ cbx.sh $t $NAME"
    bash "$0" "$t" "$NAME" || { echo "✗ gate FAILED at: $t"; exit 1; }
  done
  for project in journey journey-blur journey-selfie web-sdk i18n dashboard; do
    echo; echo "══════ cbx.sh spec $NAME $project"
    bash "$0" spec "$NAME" "$project" || { echo "✗ gate FAILED at: spec $project"; exit 1; }
  done
  cat <<'EOT'

✓ gate PASS — every surface the box can reach.

  NOT run here, and why. Everything else in this script is plumbing:
    · iOS past the Linux half — hardware: Xcode, the Simulator and a device all
      need macOS. ./sdks/scripts/ios-e2e.sh on @nasifsafwan's Mac.
    · Android instrumented tests — hardware: no /dev/kvm on the box, so no AVD
      boots. ./sdks/scripts/android-e2e.sh on an emulator or a plugged-in phone
      (`cbx.sh apk` builds the Firebase Test Lab artifact here).
    · `cbx.sh apk` — adds no coverage: the same assembleDebugAndroidTest that
      `android` just ran. It exists for the artifact, not the compile.
    · `cbx.sh api-contract` — red today for a pre-existing reason (the published
      /v1 schema under-declares its own 400/404s), and a gate nobody can turn
      green is one everybody learns to skip. Run it on a /v1 shape change.
EOT
  ;;

# Schemathesis against the API's own /v1/openapi.json. NOT in `gate`: it is red
# today for a pre-existing reason — the published schema under-declares its own
# error responses (400/404 on operations documented as 200/422 only) — and a
# gate nobody can turn green is a gate everybody learns to skip. Run it on a
# /v1 shape change and read the findings.
# `up` never builds a venv and a venv from before setup.sh learned about
# schemathesis has no schemathesis — so this leg printed "not installed" and
# exited 1 on a box that had run every other gate. Same guard `spec` uses.
api-contract) crabbox run -- bash -c \
          "[ -x .venv/bin/schemathesis ] || ./scripts/setup.sh; \
           API_URL=http://localhost:${API_PORT} TEST_KEY=${TEST_KEY} ./e2e/api-contract.sh" ;;

# CI's `security` job, on the box (G12.1): pip-audit, npm audit, trivy over
# the tree and the API image, plus the readiness-table check. Trivy runs from
# its image so nothing is installed on the box.
security) crabbox run -- bash -c '[ -x .venv/bin/python ] || ./scripts/setup.sh; ./scripts/security-check.sh' ;;

logs)   ssh "$SSH_ALIAS" "tail -40 /tmp/setup-${REPO}.log /tmp/dev-${REPO}.log 2>/dev/null" ;;

tunnel)
  L=""; for p in $TUNNEL_PORTS; do L="$L -L $p"; done
  echo "▸ tunneling$L  (Ctrl-C to stop) → GUI http://localhost:${GUI_PORT}, API http://localhost:${API_PORT}"
  # shellcheck disable=SC2086
  ssh -N $L "$SSH_ALIAS"
  ;;

pw)     shift 2 || true; [ "${1:-}" = "--" ] && shift || true
        crabbox run --no-sync -- playwright-cli "$@" ;;

get)    REMOTE="${3:?usage: get <name> <remote> <local>}"; LOCAL="${4:?usage: get <name> <remote> <local>}"
        scp -q "$SSH_ALIAS:$REMOTE" "$LOCAL"
        echo "✓ pulled $REMOTE → $LOCAL ($(wc -c < "$LOCAL") bytes)" ;;

down)
  # Stops only THIS repo's things: GUI process group + compose project named
  # after the repo. Never touches other repos, the box, or anything outside
  # the crabbox user.
  ssh "$SSH_ALIAS" "
    [ -f /tmp/dev-${REPO}.pid ] && { kill -- -\$(cat /tmp/dev-${REPO}.pid) 2>/dev/null || true; rm -f /tmp/dev-${REPO}.pid; }
    cd ~/${BOX_DIR} 2>/dev/null && {
      # gate boots the quick stack itself now, so stopping only compose would
      # strand a uvicorn on :${QUICK_API_PORT} of a shared box that said it stopped.
      QUICK_API_PORT=${QUICK_API_PORT} QUICK_GUI_PORT=${QUICK_GUI_PORT} ./scripts/quick-box.sh down >/dev/null 2>&1 || true
      docker compose -p '${REPO}' down 2>/dev/null || true
    }
    echo '✓ ${REPO} stopped (files kept for fast re-sync; wipe: rm -rf ~/${BOX_DIR})'"
  crabbox stop --id 46-62-232-186 2>/dev/null | tail -1 || true
  ;;

*)      echo "usage: bash cbx.sh {up|quick|test|security|sql|face|android|apk|ios|rn|contract|tf|e2e|spec|load|gate|logs|tunnel|pw|get|down} <name>"; exit 1 ;;
esac
