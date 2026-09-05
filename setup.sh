#!/usr/bin/env bash
# Boots the FULL veritas stack without tmux: docker compose (postgres + migrate
# + floci-gcp + real face container + API :8000) plus the built GUI on :8088.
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

# GUI — build the Vite bundle and serve dist (a static server can't run raw /src).
# spa-server.py adds the ** → /index.html fallback firebase.json has, so deep
# links resolve on the box the way they do in prod.
# npm stamps node_modules/.package-lock.json on install; a lockfile newer than
# it means a dependency changed since the box last installed (a bare -d check
# built G11.4's new font packages against a stale tree and failed).
[ frontend/node_modules/.package-lock.json -nt frontend/package-lock.json ] || (cd frontend && npm ci --no-audit --no-fund)
(cd frontend && npm run build >/dev/null)
# /dashboard, not /: probing a deep link is what tells a live SPA server apart
# from a plain `http.server` left running by an older checkout, which answers /
# and 404s every route the dashboard and journey actually use.
if ! curl -sf "http://127.0.0.1:${GUI_PORT}/dashboard" >/dev/null 2>&1; then
  # setsid --fork → child of init, own process group: survives the ssh session,
  # killable as a group by cbx.sh down. --fork is load-bearing — bare setsid(1)
  # only forks when it is already a process group leader, so the daemon stayed a
  # child of this script and the ssh call that ran it never returned (that is
  # what hung `cbx.sh quick`; same shape, same fix).
  setsid --fork nohup python3 scripts/spa-server.py "$GUI_PORT" -d frontend/dist \
    >"/tmp/dev-${REPO}.log" 2>&1 </dev/null &
  for _ in $(seq 1 15); do curl -sf "http://127.0.0.1:${GUI_PORT}/dashboard" >/dev/null 2>&1 && break; sleep 1; done
  # Not `$!`: with --fork that is the setsid wrapper, which has already exited,
  # and `cbx.sh down` kills the process GROUP read out of this file. The daemon
  # is its own group leader, so its pid is the pgid — look it up once it answers.
  pgrep -f "spa-server.py ${GUI_PORT}" | head -1 >"/tmp/dev-${REPO}.pid"
  curl -sf "http://127.0.0.1:${GUI_PORT}/dashboard" >/dev/null 2>&1 \
    || { echo "[setup] GUI server not up on :${GUI_PORT} — port held by something else? \`bash cbx.sh down\` first"; tail -5 "/tmp/dev-${REPO}.log"; exit 1; }
fi

echo "STACK READY"
echo "  API :${API_PORT} (real face + emulators) · test key vk_test_localdevlocaldevlocal000"
echo "  GUI :${GUI_PORT}"
