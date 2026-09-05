# dev-local

Run the whole stack locally with one command.

- `scripts/dev-local.sh up` — quick mode: in-memory API (`VERITAS_LOCAL=1`, stub
  face/liveness scores) + GUI static server, ready in ~2 s. Seeded test key
  `vk_test_localdevlocaldevlocal000`, level `lv_local`, customer `cus_local`.
- `scripts/dev-local.sh up full` — docker compose: Postgres 16 (primary store,
  alembic-migrated on boot), **floci-gcp** (real GCS REST surface: V4 signed
  URLs and per-bucket CORS, so the browser uploads straight to the bucket like
  it does in the cloud), the real face container (baked InsightFace models),
  API on real cloud code paths. Same code as prod. First build ~2.8 GB.
- `down` / `status` / `logs [window]` / `restart`. tmux session `veritas-dev`.
- `up` returns only once `/health` answers and the GUI serves `index.html`. A
  taken port or a failed image build fails the command with that tmux window's
  tail, instead of printing READY over a stack that never came up. The `up full`
  ceiling is 30 min because the first ~2.8 GB face build happens inside the wait.
- `scripts/quick-box.sh` — quick mode on :8001/:8089 so it can run *beside*
  compose. The dashboard e2e needs it: `_dashboard_auth` only trusts
  X-Dev-Customer when `VERITAS_LOCAL=1`. `bash cbx.sh quick <name>` on the box.

GUI: `http://localhost:8088/index.html?api=http://localhost:8000&token=<tok>`
(create sessions with the seeded key), dashboard at `/index.html?cust=cus_local`
— add `&role=reviewer` (or `viewer`) to walk the dashboard as that role; the
server defaults to admin without it. Quick mode only, like `cust`.
Deep links load cold — `scripts/spa-server.py` does the `** → /index.html`
rewrite `firebase.json` does in prod, so `/s/<token>` and `/dashboard/...` no
longer 404 on the router. `up` rebuilds and serves `frontend/dist` — the built
bundle, never `frontend/` itself: this is a Vite + React app, and a static
server 404s on `/src/main.tsx`.

Tests: `./scripts/check.sh` (api + face pytest, frontend tests + bundle guard).
Browser e2e is `e2e/specs`, and it runs against an already-running stack from
`e2e/`, not the repo root:

```sh
cd e2e && npm ci && npx playwright install chromium
../.venv/bin/python fixtures/make-camera-feed.py --tier clean --index 00
../.venv/bin/python fixtures/make-camera-feed.py --tier clean --index 00 --blur 8
API_URL=http://localhost:8000 GUI_URL=http://localhost:8088 GCS_URL=http://localhost:4588 \
  npx playwright test --project=journey      # needs `up full`
                                             # also: journey-blur, journey-selfie, web-sdk
API_URL=http://localhost:8001 GUI_URL=http://localhost:8089 \
  npx playwright test --project=dashboard    # needs scripts/quick-box.sh
```

The camera feeds are generated, not committed (`e2e/fixtures/camera/` is
gitignored) — without them Chromium silently substitutes its own fake device
and the capture specs stop testing capture. `bash cbx.sh spec <name> <project>`
does all of this on the box.
