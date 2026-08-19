# dev-local

Run the whole stack locally with one command.

- `scripts/dev-local.sh up` — quick mode: in-memory API (`VERITAS_LOCAL=1`, stub
  face/liveness scores) + GUI static server, ready in ~2 s. Seeded test key
  `vk_test_localdevlocaldevlocal000`, level `lv_local`, customer `cus_local`.
- `scripts/dev-local.sh up full` — docker compose: Postgres 16 (primary store,
  alembic-migrated on boot), fake GCS, Firestore emulator (until G0.10), the
  real face container (baked InsightFace models), API on real cloud code
  paths. Same code as prod, no model changes. First build ~2.8 GB.
- `down` / `status` / `logs [window]` / `restart`. tmux session `veritas-dev`.

GUI: `http://localhost:8088/index.html?api=http://localhost:8000&token=<tok>`
(create sessions with the seeded key), dashboard at `/index.html?cust=cus_local`
then navigate to `/dashboard`. `up` rebuilds and serves `frontend/dist`.
Tests: `cd services/api && VERITAS_LOCAL=1 ../../.venv/bin/python -m pytest tests/ -q`.
