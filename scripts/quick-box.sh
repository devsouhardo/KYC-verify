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
  pkill -f "http.server ${GUI_PORT}" 2>/dev/null || true
  echo "quick stack stopped (:${API_PORT}, :${GUI_PORT})"
}
[ "${1:-}" = down ] && { stop; exit 0; }

[ -d .venv ] || ./scripts/setup.sh
[ -d frontend/node_modules ] || (cd frontend && npm ci --no-audit --no-fund)
(cd frontend && npm run build >/dev/null)

stop
# setsid: survives the ssh session that started it, killable as a group.
(cd services/api && VERITAS_LOCAL=1 VERIFY_BASE_URL="http://localhost:${GUI_PORT}" \
  setsid nohup ../../.venv/bin/uvicorn app.main:app --port "${API_PORT}" >/tmp/quick-api.log 2>&1 </dev/null &)
setsid nohup python3 -m http.server "${GUI_PORT}" -d frontend/dist >/tmp/quick-gui.log 2>&1 </dev/null &

for _ in $(seq 1 40); do curl -sf "http://127.0.0.1:${API_PORT}/health" >/dev/null && up=1 && break; sleep 1; done
[ -n "${up:-}" ] || { echo "quick API never came up:"; tail -20 /tmp/quick-api.log; exit 1; }
curl -sf "http://127.0.0.1:${GUI_PORT}/index.html" >/dev/null || { echo "quick GUI never came up"; exit 1; }

echo "QUICK READY — API :${API_PORT} (in-memory), GUI :${GUI_PORT} · dashboard customer cus_local"
