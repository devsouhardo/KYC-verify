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
- `scripts/quick-box.sh` — quick mode on :8001/:8089 so it can run *beside*
  compose. The dashboard e2e needs it: `_dashboard_auth` only trusts
  X-Dev-Customer when `VERITAS_LOCAL=1`. `bash cbx.sh quick <name>` on the box.

GUI: `http://localhost:8088/index.html?api=http://localhost:8000&token=<tok>`
(create sessions with the seeded key), dashboard at `/index.html?cust=cus_local`
then navigate to `/dashboard`. `up` rebuilds and serves `frontend/dist`.
Tests: `./scripts/check.sh` (api + face + tsc). Browser e2e lives in
`e2e/specs` — `npx playwright test --project=journey` against `up full`.
