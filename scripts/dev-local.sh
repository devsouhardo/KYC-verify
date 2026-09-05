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
  # spa-server.py, not `http.server`: the router is createBrowserRouter and
  # firebase.json rewrites ** → /index.html, so without the fallback every deep
  # link (/s/<token>, /dashboard/sessions/<id>) 404s everywhere but prod.
  tmux new-session -d -s $S -n gui "python3 scripts/spa-server.py $GUI_PORT -d frontend/dist"
  if [ "$mode" = full ]; then
    tmux new-window -t $S -n stack "docker compose up --build"
    # The cold ~2.8 GB face build runs INSIDE this poll (setup.sh's 240 s starts
    # after `up -d --build` already blocked through the build), so the ceiling is
    # 30 min. It stays generous because it is not what catches a broken stack: a
    # build error or a taken port makes `compose up` exit, and the dead pane below
    # is seen within 2 s.
    win=stack; tries=900
    api_note="API :$API_PORT (compose, real face + emulators; first build takes minutes)"
  else
    tmux new-window -t $S -n api "cd services/api && VERITAS_LOCAL=1 VERIFY_BASE_URL=http://localhost:$GUI_PORT ../../.venv/bin/uvicorn app.main:app --port $API_PORT --reload"
    win=api; tries=30     # uvicorn is up in ~2 s; anything past a minute is broken
    api_note="API :$API_PORT (in-memory, stub face) · test key vk_test_localdevlocaldevlocal000"
  fi
  # tmux closes a window the moment its command exits, taking uvicorn's "Address
  # already in use" with it — so the failure below printed an empty tail. Keep
  # the dead pane so both it and `logs $win` still have the error.
  tmux set-option -t "$S:$win" -w remain-on-exit on 2>/dev/null || true
  # Wait like both siblings do (setup.sh:24, quick-box.sh:36). This printed READY
  # the instant tmux forked, so a compose that died on a taken port or a failed
  # image build still exited 0, and the next e2e leg failed with
  # connection-refused instead of the real error.
  ok=
  for _ in $(seq 1 $tries); do
    curl -sf "http://127.0.0.1:$API_PORT/health" >/dev/null 2>&1 && ok=1 && break
    # pane_dead=1 (or no pane at all): the command exited. Don't sit out the
    # whole ceiling waiting for something already dead.
    [ "$(tmux list-panes -t "$S:$win" -F '#{pane_dead}' 2>/dev/null)" = 0 ] || break
    sleep 2
  done
  [ -n "$ok" ] || {
    echo "API never came up on :$API_PORT ($mode) — tail of the '$win' window:"
    # grep drops the dead pane's blank padding — and turns a vanished window
    # (capture-pane fails, nothing to filter) into the compose-logs fallback.
    tmux capture-pane -pt "$S:$win" -S -30 2>/dev/null | grep -v '^ *$' \
      || docker compose logs --tail 20 api migrate 2>/dev/null || true
    echo "left running for inspection: scripts/dev-local.sh logs $win · down"
    exit 1
  }
  # The banner's URLs are a lie if the GUI never bound (port 8088 already taken).
  curl -sf "http://127.0.0.1:$GUI_PORT/index.html" >/dev/null 2>&1 \
    || { echo "GUI never came up on :$GUI_PORT — scripts/dev-local.sh logs gui"; exit 1; }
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
