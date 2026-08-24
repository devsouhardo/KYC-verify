#!/usr/bin/env bash
#
# cbx.sh — run veritas's heavy work (compose full stack, tests, e2e) on the
# shared static Hetzner box via crabbox. See "Crabbox" in CLAUDE.md.
#
#   bash cbx.sh up   <name>            # sync + setup.sh on the box → STACK READY
#   bash cbx.sh test <name>            # scripts/check.sh on the box (pytest + tsc)
#   bash cbx.sh android <name>         # sdks/android: ./gradlew build (AAR + unit tests + lint)
#   bash cbx.sh apk  <name>            # sdks/android: the Firebase Test Lab artifact
#   bash cbx.sh rn   <name>            # sdks/react-native: build + test + example typecheck + pack guard
#   bash cbx.sh tf   <name>            # infra/check.sh: terraform fmt/validate + trivy
#   bash cbx.sh spec <name> [project]  # e2e/specs: journey | journey-blur | web-sdk | dashboard
#   bash cbx.sh quick <name>           # quick in-memory stack on :8001/:8089 (what dashboard specs need)
#   bash cbx.sh ios  <name>            # refused here — macOS only, see CLAUDE.md
#   bash cbx.sh e2e  <name>            # e2e/run.sh on the box against the running stack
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

# Compile → AAR → JVM unit tests → lint. The box carries the Android SDK at
# ~/Android/Sdk; Gradle comes from the checked-in wrapper, so nothing to
# install. Instrumented tests are NOT here: no /dev/kvm on the box means no
# emulator — they stay a local device gate (CLAUDE.md → Mobile SDKs).
android) crabbox run -- bash -c 'cd sdks/android && ANDROID_HOME=$HOME/Android/Sdk ./gradlew build --console=plain' ;;

# The one thing the box CAN do for the instrumented suite: build its APK. It is
# self-instrumenting, so it is both --app and --test to Firebase Test Lab.
# Running it still needs a device; the box has no /dev/kvm.
apk)    crabbox run -- bash -c 'cd sdks/android && ANDROID_HOME=$HOME/Android/Sdk ./gradlew assembleDebugAndroidTest --console=plain \
          && ls -la build/outputs/apk/androidTest/debug/*.apk' ;;

rn)     crabbox run -- bash -c 'cd sdks/react-native && npm ci --no-audit --no-fund && npm run build && npm test \
          && npm run example:typecheck && cd ../.. && python3 sdks/scripts/check-rn-package.py' ;;

tf)     crabbox run -- ./infra/check.sh ;;

# Browser e2e against the stack that is already up. Deliberately DOES sync:
# specs change constantly, and a run of yesterday's spec against today's code
# is the most misleading green there is. Syncing cannot disturb the stack —
# the API is a built image and frontend/dist is a sync exclude.
# Pass a project: journey | journey-blur | web-sdk need `up`, dashboard needs
# `quick`. No project runs them all, which needs both stacks up.
spec)   PROJECT="${3:-}"
        case "$PROJECT" in
          dashboard) SPEC_API=$QUICK_API_PORT; SPEC_GUI=$QUICK_GUI_PORT ;;
          *)         SPEC_API=$API_PORT;       SPEC_GUI=$GUI_PORT ;;
        esac
        crabbox run -- bash -c \
          "cd e2e && { [ -d node_modules ] || npm ci --no-audit --no-fund; }; \
           npx playwright install --with-deps chromium >/dev/null 2>&1 || npx playwright install chromium; \
           [ -f fixtures/camera/bd_nid_smart-front-clean.y4m ] \
             || ../.venv/bin/python fixtures/make-camera-feed.py --tier clean --index 00; \
           [ -f fixtures/camera/bd_nid_smart-front-defocus8.y4m ] \
             || ../.venv/bin/python fixtures/make-camera-feed.py --tier clean --index 00 --blur 8; \
           API_URL=http://localhost:${SPEC_API} GUI_URL=http://localhost:${SPEC_GUI} \
           GCS_URL=http://localhost:${GCS_PORT} \
           npx playwright test ${PROJECT:+--project=$PROJECT}" ;;

# Quick mode (VERITAS_LOCAL=1) on its own ports, so it can sit beside compose.
# The dashboard specs need it: _dashboard_auth only trusts X-Dev-Customer here.
quick)  crabbox run -- bash -c "QUICK_API_PORT=${QUICK_API_PORT} QUICK_GUI_PORT=${QUICK_GUI_PORT} ./scripts/quick-box.sh" ;;

# Not a TODO — a fact. There is no macOS on the box and no way to put one there.
ios)    echo "✗ iOS cannot run on crabbox: no macOS, and Xcode does not exist for Linux."
        echo "  The gate is ./sdks/scripts/ios-e2e.sh on @nasifsafwan's Mac (CLAUDE.md -> Mobile SDKs)."
        echo "  What the box CAN check is the Linux build, which CI already does — and that only"
        echo "  compiles the capture *out*, because every Apple framework is behind #if canImport."
        exit 2 ;;

# Syncs first, for the same reason `spec` does: running the previous version of
# a test script against the current stack reports on neither.
e2e)    crabbox run -- bash -c \
          "API_URL=http://localhost:${API_PORT} TEST_KEY=${TEST_KEY} GUI_URL=http://localhost:${GUI_PORT} \
           GCS_URL=http://localhost:${GCS_PORT} ./e2e/run.sh" ;;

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
    cd ~/${BOX_DIR} 2>/dev/null && docker compose -p '${REPO}' down 2>/dev/null || true
    echo '✓ ${REPO} stopped (files kept for fast re-sync; wipe: rm -rf ~/${BOX_DIR})'"
  crabbox stop --id 46-62-232-186 2>/dev/null | tail -1 || true
  ;;

*)      echo "usage: bash cbx.sh {up|quick|test|android|apk|rn|tf|e2e|spec|logs|tunnel|pw|get|down} <name>"; exit 1 ;;
esac
