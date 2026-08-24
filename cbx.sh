#!/usr/bin/env bash
#
# cbx.sh — run veritas's heavy work (compose full stack, tests, e2e) on the
# shared static Hetzner box via crabbox. See "Crabbox" in CLAUDE.md.
#
#   bash cbx.sh up   <name>            # sync + setup.sh on the box → STACK READY
#   bash cbx.sh test <name>            # scripts/check.sh on the box (pytest + tsc)
#   bash cbx.sh android <name>         # sdks/android: ./gradlew build (AAR + unit tests + lint)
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
TUNNEL_PORTS="8000:localhost:8000 8088:localhost:8088 4588:localhost:4588"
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

e2e)    crabbox run --no-sync -- bash -c \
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

*)      echo "usage: bash cbx.sh {up|test|android|e2e|logs|tunnel|pw|get|down} <name>"; exit 1 ;;
esac
