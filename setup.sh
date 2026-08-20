#!/usr/bin/env bash
# Boots the FULL veritas stack without tmux: docker compose (postgres + migrate
# + fake-GCS + real face container + API :8000) plus the built GUI on :8088.
# Dual-use:
#   • on the box — `bash cbx.sh up` runs it there (face image build is the heavy part)
#   • locally    — `bash setup.sh` boots the same stack (day-to-day, prefer scripts/dev-local.sh)
# Idempotent — every step checks before acting; safe to re-run.
set -euo pipefail
cd "$(dirname "$0")"
REPO="$(basename "$(pwd)")" # namespaces compose project + pid/log files on the shared box
API_PORT=8000
GUI_PORT=8088

# docker — box: rootless dockerd (user service, DOCKER_HOST in ~/.bashrc); locally: system docker
if ! docker info >/dev/null 2>&1; then
  systemctl --user start docker 2>/dev/null || sudo systemctl start docker 2>/dev/null || true
  for _ in $(seq 1 20); do docker info >/dev/null 2>&1 && break; sleep 1; done
  docker info >/dev/null 2>&1 || { echo "[setup] dockerd failed"; exit 1; }
fi

# full stack — project-scoped so `cbx.sh down` cleans only this repo's containers
echo "[setup] compose up (first face-image build takes minutes)…"
docker compose -p "$REPO" up -d --build
for _ in $(seq 1 120); do curl -sf "http://127.0.0.1:${API_PORT}/health" >/dev/null 2>&1 && break; sleep 2; done
curl -sf "http://127.0.0.1:${API_PORT}/health" >/dev/null 2>&1 \
  || { echo "[setup] API not healthy"; docker compose -p "$REPO" logs --tail 20 api migrate; exit 1; }

# GUI — build the Vite bundle and serve dist (a static server can't run raw /src)
[ -d frontend/node_modules ] || (cd frontend && npm ci --no-audit --no-fund)
(cd frontend && npm run build >/dev/null)
if ! curl -sf "http://127.0.0.1:${GUI_PORT}" >/dev/null 2>&1; then
  # setsid → own process group: survives the ssh session, killable as a group by cbx.sh down
  setsid nohup python3 -m http.server "$GUI_PORT" -d frontend/dist \
    >"/tmp/dev-${REPO}.log" 2>&1 </dev/null &
  echo $! >"/tmp/dev-${REPO}.pid"
  for _ in $(seq 1 15); do curl -sf "http://127.0.0.1:${GUI_PORT}" >/dev/null 2>&1 && break; sleep 1; done
  curl -sf "http://127.0.0.1:${GUI_PORT}" >/dev/null 2>&1 || { echo "[setup] GUI server not up"; exit 1; }
fi

echo "STACK READY"
echo "  API :${API_PORT} (real face + emulators) · test key vk_test_localdevlocaldevlocal000"
echo "  GUI :${GUI_PORT}"
