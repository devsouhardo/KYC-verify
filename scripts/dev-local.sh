#!/usr/bin/env bash
# One-command dev stack. Two modes:
#   quick (default): in-memory API (VERITAS_LOCAL=1) + GUI server. Zero deps
#     beyond the venv; face/liveness are stubs. Starts in ~2 s.
#   full: docker compose — Postgres + floci-gcp (real GCS REST surface, V4
#     signed URLs and bucket CORS) + the real face container
#     (baked models) + API on real cloud code paths. First run builds ~2.8 GB.
#
#   scripts/dev-local.sh up [full] | down | status | logs [svc] | restart
set -euo pipefail
cd "$(dirname "$0")/.."
S=veritas-dev
GUI_PORT=8088; API_PORT=8000

up() {
  mode="${1:-quick}"
  command -v tmux >/dev/null || { echo "tmux required"; exit 1; }
  tmux has-session -t $S 2>/dev/null && { echo "already up (scripts/dev-local.sh status)"; exit 0; }
  # Bootstrap through setup.sh so the dep list can never drift from
  # requirements.txt (it used to: a hardcoded pip list lived here).
  [ -d .venv ] && [ -d frontend/node_modules ] || ./scripts/setup.sh
  # The GUI is a Vite app: serve the built bundle, never raw src (a static
  # server can't run /src/main.tsx). Rebuild each up — it's sub-second.
  (cd frontend && npm run build >/dev/null)
  tmux new-session -d -s $S -n gui "cd frontend/dist && python3 -m http.server $GUI_PORT"
  if [ "$mode" = full ]; then
    tmux new-window -t $S -n stack "docker compose up --build"
    api_note="API :$API_PORT (compose, real face + emulators; first build takes minutes)"
  else
    tmux new-window -t $S -n api "cd services/api && VERITAS_LOCAL=1 VERIFY_BASE_URL=http://localhost:$GUI_PORT ../../.venv/bin/uvicorn app.main:app --port $API_PORT --reload"
    api_note="API :$API_PORT (in-memory, stub face) · test key vk_test_localdevlocaldevlocal000"
  fi
  cat <<EOT
up ($mode).
  $api_note
  GUI journey:   http://localhost:$GUI_PORT/index.html?api=http://localhost:$API_PORT&token=<tok>
  GUI dashboard: http://localhost:$GUI_PORT/index.html?api=http://localhost:$API_PORT&cust=cus_local (then /dashboard)
  create a session:
    curl -s -X POST http://localhost:$API_PORT/v1/sessions -H 'Authorization: Bearer vk_test_localdevlocaldevlocal000' \\
      -H 'Content-Type: application/json' -d '{"level":"lv_local","reference":"me"}'
  attach: tmux attach -t $S   · stop: scripts/dev-local.sh down
EOT
}

case "${1:-up}" in
  up) up "${2:-quick}" ;;
  down) tmux kill-session -t $S 2>/dev/null || true; docker compose down 2>/dev/null || true; echo down ;;
  status) tmux has-session -t $S 2>/dev/null && { tmux list-windows -t $S; curl -sf localhost:$API_PORT/health && echo; } || echo "not running" ;;
  logs) tmux capture-pane -pt "$S:${2:-api}" -S -200 ;;
  restart) "$0" down; "$0" up "${2:-quick}" ;;
  *) echo "usage: $0 up [quick|full] | down | status | logs [window] | restart"; exit 1 ;;
esac
