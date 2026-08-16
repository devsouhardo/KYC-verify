# verify

Verify-before-ship loop for this repo. Run after building any feature, before
declaring done or opening a PR.

1. **Unit gate**: `cd services/api && VERITAS_LOCAL=1 ../../.venv/bin/python -m pytest tests/ -q`
   — must be green. Add a focused test for the change if none covers it.
2. **Stack up**: `scripts/dev-local.sh up` (quick) — or `up full` when the
   change touches face/rectify/storage code paths.
3. **Drive the real app**: `API_URL=http://localhost:8000 TEST_KEY=vk_test_localdevlocaldevlocal000 GUI_URL=http://localhost:8088 ./e2e/run.sh`
   — API journeys + GUI screenshot walk. For UI changes, also screenshot the
   specific screen(s) with the playwright CLI and LOOK at them.
4. **Proof**: keep `e2e/artifacts/gui-*.png` from the run; embed relevant shots
   in the PR body (repo convention: UI PRs carry screenshots).
5. **Container check** (deploy-affecting changes): `docker build services/api`
   and rerun step 3 against the container on :18080.
6. Fix and repeat until green, then `scripts/dev-local.sh down`, commit
   (conventional commits), push to `dev`, PR `dev -> main`.

A verifier sub-agent should run steps 2-4 fresh — the builder checking its own
work misses what a clean session catches.
