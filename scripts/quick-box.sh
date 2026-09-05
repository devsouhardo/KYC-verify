#!/usr/bin/env bash
# Quick mode (VERITAS_LOCAL=1, in-memory store, stub face) on its own ports, so
# it can run BESIDE the compose stack rather than instead of it.
#
# It exists for the dashboard e2e: `_dashboard_auth` only trusts the
# X-Dev-Customer header when VERITAS_LOCAL=1 — compose and the cloud both
# demand a real Firebase ID token — so those specs need a quick-mode stack, and
# on the shared box they cannot take 8000/8088 from compose.
#
#   ./scripts/quick-box.sh          # boot (idempotent)
#   ./scripts/quick-box.sh down     # stop just this
#
# Driven remotely by `bash cbx.sh quick <name>`.
set -euo pipefail
cd "$(dirname "$0")/.."
API_PORT="${QUICK_API_PORT:-8001}"
GUI_PORT="${QUICK_GUI_PORT:-8089}"

stop() {
  pkill -f "uvicorn app.main:app --port ${API_PORT}" 2>/dev/null || true
  pkill -f "spa-server.py ${GUI_PORT}" 2>/dev/null || true
  echo "quick stack stopped (:${API_PORT}, :${GUI_PORT})"
}
[ "${1:-}" = down ] && { stop; exit 0; }

[ -d .venv ] || ./scripts/setup.sh
[ -d frontend/node_modules ] || (cd frontend && npm ci --no-audit --no-fund)
(cd frontend && npm run build >/dev/null)

stop
# `setsid --fork`, not bare `setsid`: setsid(1) only forks when it is already a
# process group leader, and here it is not — so it kept the script as its parent,
# the script sat in do_wait forever, and `cbx.sh quick` never returned. That hung
# `cbx.sh gate` at its second step, before a single gate had run. --fork makes
# the daemon a child of init immediately, so nothing can wait on it and nothing
# holds the ssh channel open. Killable as a group, same as before.
(cd services/api && VERITAS_LOCAL=1 VERIFY_BASE_URL="http://localhost:${GUI_PORT}" \
  setsid --fork nohup ../../.venv/bin/uvicorn app.main:app --port "${API_PORT}" >/tmp/quick-api.log 2>&1 </dev/null &)
setsid --fork nohup python3 scripts/spa-server.py "${GUI_PORT}" -d frontend/dist >/tmp/quick-gui.log 2>&1 </dev/null &

for _ in $(seq 1 40); do curl -sf "http://127.0.0.1:${API_PORT}/health" >/dev/null && up=1 && break; sleep 1; done
[ -n "${up:-}" ] || { echo "quick API never came up:"; tail -20 /tmp/quick-api.log; exit 1; }
# Its own retry loop, not a single shot: the GUI used to be probed exactly once,
# and passed only because the API loop above happened to burn enough seconds
# first. The moment the API came up faster the gate failed on a server that was
# still binding.
for _ in $(seq 1 30); do curl -sf "http://127.0.0.1:${GUI_PORT}/index.html" >/dev/null && gui=1 && break; sleep 1; done
[ -n "${gui:-}" ] || { echo "quick GUI never came up:"; tail -20 /tmp/quick-gui.log; exit 1; }

echo "QUICK READY — API :${API_PORT} (in-memory), GUI :${GUI_PORT} · dashboard customer cus_local"
